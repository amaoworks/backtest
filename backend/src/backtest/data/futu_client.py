# WebAPI 的 time_key 是 Unix 毫秒。这里把它格式化成美东墙钟时间，再交给
# normalize_futu_rows。在线 5 分钟 K 线的时间是该根 K 线的结束时间
# （常规交易日从 09:35 到 16:00），所以富途配置用 bar_end。
import base64
import hashlib
import json
import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol, cast
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from backtest.data.calendar import expected_labels, next_session
from backtest.data.errors import DataError
from backtest.strategies.schemas import Period

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
SignAlg = Literal["Ed25519", "RSA-SHA256"]
_MAX_PAGES = 400


class TokenBucket:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()
        self._stamps: deque[float] = deque()

    def acquire(self, stop: threading.Event | None = None) -> None:
        while True:
            _check_stop(stop)
            with self._lock:
                now = self._monotonic()
                while self._stamps and now - self._stamps[0] >= self.window_seconds:
                    self._stamps.popleft()
                if len(self._stamps) < self.limit:
                    self._stamps.append(now)
                    return
                delay = self.window_seconds - (now - self._stamps[0])
            if stop is None:
                self._sleep(delay)
            else:
                stop.wait(delay)


@dataclass(frozen=True, slots=True)
class HttpResult:
    status: int
    headers: Mapping[str, str]
    payload: object


class Sender(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> HttpResult: ...


@dataclass(frozen=True, slots=True)
class SymbolInfo:
    code: str
    name: str
    stock_type: str
    listing_date: str | None


@dataclass(frozen=True, slots=True)
class Quota:
    used: int
    remaining: int
    symbols: frozenset[str]


type HistoryRows = Callable[[str, date, date, Period, str], list[dict[str, object]]]


class HistoryClient(Protocol):
    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]: ...

    def quota(self, *, stop: threading.Event | None = None) -> Quota: ...

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None: ...

    def symbol(self, code: str) -> SymbolInfo: ...


class FutuQuoteClient:
    def __init__(
        self,
        *,
        api_base: str = "https://webapi.futunn.com",
        api_key: str = "",
        private_key_pem: str = "",
        private_key_file: str = "",
        sign_alg: SignAlg = "Ed25519",
        rate_limit: int = 40,
        sender: Sender | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        sync_clock: bool | None = None,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.bucket = TokenBucket(rate_limit, 30, monotonic=monotonic, sleep=sleep)
        self._api_key = api_key.strip()
        self._private_key_pem = private_key_pem
        self._private_key_file = private_key_file
        self._sign_alg = sign_alg
        self._sender = sender or self._http_send
        self._sync_clock = sender is None if sync_clock is None else sync_clock
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._http: httpx.Client | None = None
        self._key: ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey | None = None
        self._clock_ready = False
        self._offset_ms = 0
        self._symbol_cache: dict[str, tuple[float, SymbolInfo]] = {}
        self._symbol_ttl_seconds = 300.0
        self._monotonic = monotonic

    @property
    def configured(self) -> bool:
        return bool(
            self._api_key
            and (self._private_key_pem.strip() or self._private_key_file.strip())
        )

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]:
        # 传入 start 时，接口仍最多返回 1000 根，并且 has_more 为 false、没有
        # next_time。长区间要按已覆盖的最后交易日接着请求。
        if start > end:
            return []
        found: dict[str, dict[str, object]] = {}
        window_start = start
        for _window in range(_MAX_PAGES):
            _check_stop(stop)
            if window_start > end:
                break
            rows = self._history_span(code, window_start, end, period, adjustment, stop)
            if not rows:
                break
            added = False
            last_key = ""
            last_day: date | None = None
            per_day: dict[date, int] = {}
            for row in rows:
                key = str(row["time_key"])
                day = date.fromisoformat(key[:10])
                per_day[day] = per_day.get(day, 0) + 1
                if key not in found:
                    found[key] = row
                    added = True
                if key >= last_key:
                    last_key = key
                    last_day = day
            if not added or last_day is None:
                break
            nxt = _resume_after(window_start, last_day, per_day[last_day], end, period)
            if nxt is None or nxt <= window_start or nxt > end:
                break
            window_start = nxt
        else:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "富途历史 K 线分页未结束。")
        return [found[key] for key in sorted(found)]

    def _history_span(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        stop: threading.Event | None,
    ) -> list[dict[str, object]]:
        # 分 K 的 end 是该日 00:00，不含当天。要包含 end 当日，截止日要改成次日。
        query_end = end if period == "1d" else end + timedelta(days=1)
        base_query = [
            ("start", start.isoformat()),
            ("ktype", "2" if period == "1d" else "6"),
            ("autype", _autype(adjustment)),
            ("extended_time", "0"),
        ]
        path = f"/api/v1.0/quote/{quote(code, safe='.')}/history-kline"
        found: dict[str, dict[str, object]] = {}
        page_token = ""
        next_time = ""
        seen_tokens: set[str] = set()
        for _page in range(_MAX_PAGES):
            _check_stop(stop)
            query = list(base_query)
            if page_token:
                query.append(("page_token", page_token))
            elif next_time:
                query.append(("next_time", next_time))
            else:
                query.append(("end", query_end.isoformat()))
            logger.info(
                "futu history kline",
                extra={
                    "symbol": code,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                },
            )
            payload = self._call("GET", path, query, None, stop)
            data = _mapping(payload.get("data"), "富途历史 K 线响应无法解析。")
            precision = _non_negative_int(data.get("volume_precision"), default=0)
            for row in _kline_rows(
                data.get("kline_list"), period, precision, start, end
            ):
                found.setdefault(str(row["time_key"]), row)
            page_map = _mapping(payload.get("pagination"), "")
            if page_map.get("has_more") is not True:
                break
            token = page_map.get("next_page_token")
            cursor = data.get("next_time")
            if isinstance(token, str) and token and token not in seen_tokens:
                seen_tokens.add(token)
                page_token = token
                next_time = ""
                continue
            cursor_text = _cursor(cursor)
            if cursor_text and cursor_text != next_time:
                page_token = ""
                next_time = cursor_text
                continue
            break
        else:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "富途历史 K 线分页未结束。")
        return [found[key] for key in sorted(found)]

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        payload = self._call(
            "GET",
            "/api/v1.0/quote/quotas/history-kline",
            [("pool", "standard")],
            None,
            stop,
        )
        data = _mapping(payload.get("data"), "富途额度响应无法解析。")
        # WebAPI 额度明细是不透明的 target_id，不包含股票代码。
        return Quota(
            _as_int(data.get("used")), _as_int(data.get("remaining")), frozenset()
        )

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        snapshot = self.quota(stop=stop)
        if snapshot.remaining > 0 or code in snapshot.symbols or code in known_symbols:
            return
        raise DataError("FUTU_QUOTA_EXCEEDED", "富途历史 K 线额度已用完")

    def symbol(self, code: str) -> SymbolInfo:
        with self._lock:
            now = self._monotonic()
            cached = self._symbol_cache.get(code)
            if cached is not None and now - cached[0] < self._symbol_ttl_seconds:
                return cached[1]
        body = json.dumps({"code_list": [code]}, separators=(",", ":")).encode()
        payload = self._call("POST", "/api/v1.0/quote/stock-basicinfo", [], body, None)
        data = _mapping(payload.get("data"), "富途没有返回该代码。")
        rows = data.get("basic_list")
        matched: dict[str, object] | None = None
        if isinstance(rows, list):
            for item in cast(list[object], rows):
                if not isinstance(item, dict):
                    continue
                record = cast(dict[str, object], item)
                if str(record.get("code") or code) == code:
                    matched = record
                    break
            if matched is None and rows and isinstance(rows[0], dict):
                matched = cast(dict[str, object], rows[0])
        if matched is None:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "富途没有返回该代码。")
        stock_type = str(matched.get("stock_type") or "")
        if stock_type not in {"STOCK", "ETF"}:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "富途没有返回该代码。")
        name = str(matched.get("name") or matched.get("sc_name") or code)
        info = SymbolInfo(
            code, name, stock_type, _listing_date(code, matched.get("listing_date"))
        )
        with self._lock:
            self._symbol_cache[code] = (self._monotonic(), info)
        return info

    def close(self) -> None:
        with self._lock:
            http = self._http
            self._http = None
        if http is not None:
            http.close()

    def _call(
        self,
        method: str,
        path: str,
        query: list[tuple[str, str]],
        body: bytes | None,
        stop: threading.Event | None,
    ) -> dict[str, object]:
        delay = 1.0
        last: Exception | None = None
        last_result: HttpResult | None = None
        resynced = False
        for _attempt in range(3):
            _check_stop(stop)
            try:
                self._ensure_clock(stop)
                self.bucket.acquire(stop)
                result = self._signed(method, path, query, body)
            except DataError:
                raise
            except Exception as error:
                last = error
                last_result = None
                self._wait(delay, stop)
                delay *= 2
                continue
            last_result = result
            kind = _classify(result)
            if kind == "ok":
                return _mapping(result.payload, "富途返回了无法解析的响应。")
            if kind == "clock":
                if self._sync_clock and not resynced:
                    with self._lock:
                        self._clock_ready = False
                    resynced = True
                    continue
                raise _failure(result)
            if kind == "retry":
                _ret, err_code, _message = _error_parts(result.payload)
                self._wait(_retry_seconds(result.headers, err_code, delay), stop)
                delay *= 2
                continue
            raise _failure(result)
        if last_result is not None:
            raise _failure(last_result)
        raise DataError("DATA_SOURCE_UNAVAILABLE", "富途行情服务暂不可用") from last

    def _signed(
        self,
        method: str,
        path: str,
        query: list[tuple[str, str]],
        body: bytes | None,
    ) -> HttpResult:
        query_string = urlencode(query, quote_via=quote)
        body_part = "" if body is None else hashlib.sha256(body).hexdigest()
        with self._lock:
            offset_ms = self._offset_ms
        timestamp = str(int(self._clock() * 1000) + offset_ms)
        nonce = secrets.token_hex(16)
        message = "\n".join((timestamp, method, path, query_string, body_part)).encode()
        headers = {
            "X-Api-Key": self._api_key,
            "Authorization": self._signature(message),
            "X-Timestamp": timestamp,
            "X-Nonce": nonce,
            "Accept": "application/json",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        url = self.api_base + path
        if query_string:
            url = f"{url}?{query_string}"
        return self._sender(method, url, headers, body)

    def _signature(self, message: bytes) -> str:
        key = self._private_key()
        if isinstance(key, ed25519.Ed25519PrivateKey):
            raw = key.sign(message)
        else:
            raw = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
        return base64.b64encode(raw).decode("ascii")

    def _private_key(self) -> ed25519.Ed25519PrivateKey | rsa.RSAPrivateKey:
        with self._lock:
            if self._key is not None:
                return self._key
            pem = self._private_key_pem.strip()
            if not pem and self._private_key_file:
                try:
                    pem = (
                        Path(self._private_key_file).read_text(encoding="utf-8").strip()
                    )
                except OSError as error:
                    raise DataError(
                        "DATA_SOURCE_UNAVAILABLE", "无法读取富途 WebAPI 私钥。"
                    ) from error
            if not self._api_key or not pem:
                raise DataError(
                    "DATA_SOURCE_UNAVAILABLE", "未配置富途 WebAPI 的 AppKey 或私钥。"
                )
            if "\n" not in pem and "\\n" in pem:
                pem = pem.replace("\\r\\n", "\n").replace("\\n", "\n")
            try:
                loaded = serialization.load_pem_private_key(pem.encode(), password=None)
            except (ValueError, TypeError) as error:
                raise DataError(
                    "DATA_SOURCE_UNAVAILABLE", "富途 WebAPI 私钥无法解析。"
                ) from error
            if self._sign_alg == "Ed25519" and isinstance(
                loaded, ed25519.Ed25519PrivateKey
            ):
                self._key = loaded
                return loaded
            if self._sign_alg == "RSA-SHA256" and isinstance(loaded, rsa.RSAPrivateKey):
                self._key = loaded
                return loaded
            raise DataError("DATA_SOURCE_UNAVAILABLE", "签名算法与私钥类型不一致。")

    def _ensure_clock(self, stop: threading.Event | None) -> None:
        with self._lock:
            if self._clock_ready or not self._sync_clock:
                return
        _check_stop(stop)
        url = f"{self.api_base}/api/v1.0/server-time"
        try:
            result = self._sender("GET", url, {"Accept": "application/json"}, None)
        except Exception:
            logger.warning("futu server time sync failed", exc_info=True)
            with self._lock:
                self._clock_ready = True
            return
        payload = _object_map(result.payload)
        if result.status != 200 or payload is None:
            logger.warning("futu server time sync returned status %s", result.status)
            with self._lock:
                self._clock_ready = True
            return
        raw = payload.get("server_time_ms")
        try:
            server_ms = int(str(raw))
        except (TypeError, ValueError):
            logger.warning("futu server time sync payload unparseable")
            with self._lock:
                self._clock_ready = True
            return
        offset_ms = server_ms - int(self._clock() * 1000)
        with self._lock:
            self._offset_ms = offset_ms
            self._clock_ready = True

    def _http_send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> HttpResult:
        with self._lock:
            if self._http is None:
                self._http = httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0))
            http = self._http
        response = http.request(method, url, headers=dict(headers), content=body)
        try:
            payload = cast(object, response.json())
        except ValueError:
            payload = {"ret_msg": response.text[:500]}
        lowered = {key.lower(): value for key, value in response.headers.items()}
        return HttpResult(response.status_code, lowered, payload)

    def _wait(self, delay: float, stop: threading.Event | None) -> None:
        if stop is None:
            self._sleep(delay)
        else:
            stop.wait(delay)


def _session_bars(day: date, period: Period) -> int:
    if period == "1d":
        return 1
    return len(expected_labels(day, period))


def _session_after(day: date) -> date | None:
    try:
        return next_session(day + timedelta(days=1))
    except (ValueError, OverflowError):
        return None


def _resume_after(
    window_start: date,
    last_day: date,
    last_count: int,
    end: date,
    period: Period,
) -> date | None:
    """Where to start the next request after a page that did not reach `end`.

    A full session means the following session is next. A partial session that
    starts after this window is requested again. A partial window-start day
    cannot be resumed by date, so the following session is used instead.
    """
    complete = last_count >= max(_session_bars(last_day, period), 1)
    if last_day < end:
        if not complete and last_day > window_start:
            return last_day
        return _session_after(last_day)
    if not complete and last_day > window_start:
        return last_day
    return None


def _autype(adjustment: str) -> str:
    if adjustment == "none":
        return "0"
    if adjustment == "qfq":
        return "1"
    if adjustment == "hfq":
        return "2"
    raise DataError("VALIDATION_ERROR", "复权方式无效。")


def _kline_rows(
    value: object,
    period: Period,
    precision: int,
    start: date,
    end: date,
) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    rows: list[dict[str, object]] = []
    for item in cast(list[object], value):
        if not isinstance(item, dict):
            continue
        record = cast(dict[str, object], item)
        trading = _calendar_date(record.get("date"))
        time_key = _time_key(record.get("time_key"), period, trading)
        if time_key is None:
            continue
        day = date.fromisoformat(time_key[:10]) if trading is None else trading
        if day < start or day > end:
            continue
        rows.append(
            {
                "time_key": time_key
                if period == "5m"
                else f"{day.isoformat()} 00:00:00",
                "open": record.get("open"),
                "high": record.get("high"),
                "low": record.get("low"),
                "close": record.get("close"),
                "volume": _scaled_volume(record.get("volume"), precision),
            }
        )
    return rows


def _time_key(value: object, period: Period, trading: date | None) -> str | None:
    if period == "1d" and trading is not None:
        return f"{trading.isoformat()} 00:00:00"
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        millis = int(value)
    except (TypeError, ValueError):
        return None
    if millis <= 0:
        return None
    instant = datetime.fromtimestamp(millis / 1000, ET)
    return instant.strftime("%Y-%m-%d %H:%M:%S")


def _calendar_date(value: object) -> date | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 19000101 or value > 21001231:
        return None
    try:
        return date(value // 10000, value // 100 % 100, value % 100)
    except ValueError:
        return None


def _scaled_volume(value: object, precision: int) -> object:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if precision > 0:
        number /= 10**precision
    if number.is_integer():
        return int(number)
    return number


def _listing_date(code: str, value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    zone = ET if code.startswith("US.") else ZoneInfo("UTC")
    return datetime.fromtimestamp(value / 1000, zone).date().isoformat()


def _classify(result: HttpResult) -> str:
    ret, err_code, _message = _error_parts(result.payload)
    if _clock_rejected(result):
        return "clock"
    if result.status in {429, 502, 503, 504} or ret in {-11, -13}:
        return "retry"
    if err_code in {"rate_limited", "history_quota_busy", "quota_unavailable"}:
        return "retry"
    if ret in {0, None} and result.status == 200:
        payload = _object_map(result.payload)
        if payload is not None and (ret == 0 or "data" in payload):
            return "ok"
    return "error"


def _clock_rejected(result: HttpResult) -> bool:
    ret, _err_code, message = _error_parts(result.payload)
    return ret == -12006 or (result.status == 401 and "鉴权" in message)


def _failure(result: HttpResult) -> DataError:
    ret, err_code, message = _error_parts(result.payload)
    if (
        ret == -9
        or err_code == "permission_denied"
        or result.status == 439
        or _permission(message)
    ):
        return DataError("FUTU_PERMISSION_DENIED", "富途账号没有该标的或周期的行情权限")
    if (
        ret == -12
        or err_code == "history_quota_exceeded"
        or "额度" in message
        or "quota" in message.lower()
    ):
        return DataError("FUTU_QUOTA_EXCEEDED", "富途历史 K 线额度已用完")
    if ret == -7 or err_code == "invalid_symbol":
        return DataError("DATA_SOURCE_UNAVAILABLE", "富途没有返回该代码。")
    if result.status == 401 or ret == -12006:
        return DataError("DATA_SOURCE_UNAVAILABLE", "富途 WebAPI 鉴权失败。")
    return DataError("DATA_SOURCE_UNAVAILABLE", message or "富途行情服务暂不可用")


def _error_parts(payload: object) -> tuple[int | None, str, str]:
    if not isinstance(payload, dict):
        return None, "", ""
    record = cast(dict[str, object], payload)
    raw = record.get("ret_code", record.get("code"))
    message = str(record.get("ret_msg") or record.get("message") or "")
    err_code = ""
    error = record.get("error")
    if isinstance(error, dict):
        error_map = cast(dict[str, object], error)
        err_code = str(error_map.get("code") or "")
        if not message:
            message = str(error_map.get("message") or "")
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        return None, err_code, message
    try:
        return int(raw), err_code, message
    except ValueError:
        return None, err_code, message


def _retry_seconds(headers: Mapping[str, str], err_code: str, fallback: float) -> float:
    if err_code == "history_quota_busy":
        return 1.0
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            return fallback
    return fallback


def _cursor(value: object) -> str:
    if isinstance(value, bool) or value in (None, "", 0):
        return ""
    return str(value)


def _object_map(value: object) -> dict[str, object] | None:
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _mapping(value: object, message: str) -> dict[str, object]:
    mapping = _object_map(value)
    if mapping is not None:
        return mapping
    if message:
        raise DataError("DATA_SOURCE_UNAVAILABLE", message)
    return {}


def _non_negative_int(value: object, *, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value > 0 else 0


def _check_stop(stop: threading.Event | None) -> None:
    if stop is not None and stop.is_set():
        raise InterruptedError("富途请求已取消。")


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise DataError("DATA_SOURCE_UNAVAILABLE", "富途额度响应无法解析。")
    return int(value)


def _permission(message: str) -> bool:
    lowered = message.lower()
    return "权限" in message or "permission" in lowered or "no right" in lowered
