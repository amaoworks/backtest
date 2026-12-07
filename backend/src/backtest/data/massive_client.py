# Massive（原 Polygon）聚合 K 线。免费档约两年、收盘后才放行；adjusted 只处理拆股，
# 所以这里只提供不复权。5 分钟按月翻页，日 K 碰到套餐窗口则对半切分，能拿到的日期照常返回。
import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from typing import cast
from urllib.parse import quote, urlencode

import httpx

from backtest.data.calendar import is_session, next_session, rth_bounds
from backtest.data.errors import DataError
from backtest.data.futu_client import HttpResult, Quota, Sender, SymbolInfo, TokenBucket
from backtest.data.snapshot import ET
from backtest.strategies.schemas import Period

logger = logging.getLogger(__name__)

_MAX_PAGES = 40
_STOCK_TYPES = {"CS", "ADRC", "ADRP", "ADRR", "ADR", "OS", "PFD"}


def vendor_ticker(code: str) -> str:
    text = code.strip().upper()
    if text.startswith("US."):
        text = text[3:]
    return text


class MassiveQuoteClient:
    def __init__(
        self,
        *,
        api_base: str = "https://api.massive.com",
        api_key: str = "",
        rate_limit_per_minute: int = 5,
        sender: Sender | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self._api_key = api_key.strip()
        self.bucket = TokenBucket(
            max(1, rate_limit_per_minute), 60, monotonic=monotonic, sleep=sleep
        )
        self._sender = sender or self._http_send
        self._sleep = sleep
        self._lock = threading.Lock()
        self._http: httpx.Client | None = None
        self._symbol_cache: dict[str, tuple[float, SymbolInfo]] = {}
        self._symbol_ttl_seconds = 300.0
        self._monotonic = monotonic

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    @property
    def time_semantics(self) -> str:
        return "bar_start"

    def supports(self, period: str, adjustment: str) -> bool:
        return period in {"1d", "5m"} and adjustment == "none"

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
        self._require_config()
        if not self.supports(period, adjustment):
            raise DataError(
                "DATA_SOURCE_UNAVAILABLE",
                "Massive 只提供不复权 K 线，拆股调整不能当作前复权。",
            )
        ticker = quote(vendor_ticker(code), safe=".")
        if period == "5m":
            return self._monthly(ticker, start, end, period, stop)
        try:
            return self._split(ticker, start, end, period, stop, depth=0)
        except DataError as error:
            if error.code == "QUOTE_WINDOW":
                return []
            raise

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        self._require_config()
        url = f"{self.api_base}/v3/reference/tickers/AAPL"
        result = self._request("GET", url, stop)
        if result.status == 200 and _status_ok(result.payload):
            return Quota(0, 0, frozenset())
        raise _failure(result, "Massive 行情暂不可用")

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        del code, known_symbols, stop
        self._require_config()

    def symbol(self, code: str) -> SymbolInfo:
        self._require_config()
        now = self._monotonic()
        with self._lock:
            cached = self._symbol_cache.get(code)
            if cached is not None and now - cached[0] < self._symbol_ttl_seconds:
                return cached[1]
        ticker = quote(vendor_ticker(code), safe=".")
        url = f"{self.api_base}/v3/reference/tickers/{ticker}"
        result = self._request("GET", url, None)
        payload = _object(result.payload)
        results = _object(payload.get("results")) if payload else None
        if result.status == 404 or results is None:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "Massive 没有返回该代码。")
        if result.status != 200:
            raise _failure(result, "Massive 没有返回该代码。")
        kind = str(results.get("type") or "").upper()
        if kind == "ETF":
            stock_type = "ETF"
        elif kind in _STOCK_TYPES:
            stock_type = "STOCK"
        else:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "Massive 返回的不是股票或 ETF。")
        name = str(results.get("name") or vendor_ticker(code))
        listed = results.get("list_date")
        listing = str(listed)[:10] if isinstance(listed, str) and listed else None
        info = SymbolInfo(code, name, stock_type, listing)
        with self._lock:
            self._symbol_cache[code] = (now, info)
        return info

    def close(self) -> None:
        with self._lock:
            http = self._http
            self._http = None
        if http is not None:
            http.close()

    def _monthly(
        self,
        ticker: str,
        start: date,
        end: date,
        period: Period,
        stop: threading.Event | None,
    ) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        errors: list[DataError] = []
        for span_start, span_end in _months(start, end):
            _check_stop(stop)
            try:
                rows.extend(self._pages(ticker, span_start, span_end, period, stop))
            except DataError as error:
                if error.code != "QUOTE_WINDOW":
                    raise
                errors.append(error)
        if not rows and errors:
            raise errors[-1]
        return rows

    def _split(
        self,
        ticker: str,
        start: date,
        end: date,
        period: Period,
        stop: threading.Event | None,
        *,
        depth: int,
    ) -> list[dict[str, object]]:
        try:
            return self._pages(ticker, start, end, period, stop)
        except DataError as error:
            if error.code != "QUOTE_WINDOW":
                raise
            if depth >= 6 or start >= end:
                if depth == 0:
                    raise
                return []
        # date 不能加上带秒的 timedelta，这里只按整天对半切。
        midpoint = start + timedelta(days=(end - start).days // 2)
        left = self._split(ticker, start, midpoint, period, stop, depth=depth + 1)
        right_start = midpoint + timedelta(days=1)
        if right_start > end:
            return left
        right = self._split(ticker, right_start, end, period, stop, depth=depth + 1)
        return left + right

    def _pages(
        self,
        ticker: str,
        start: date,
        end: date,
        period: Period,
        stop: threading.Event | None,
    ) -> list[dict[str, object]]:
        multiplier = "1" if period == "1d" else "5"
        timespan = "day" if period == "1d" else "minute"
        query = urlencode(
            {"adjusted": "false", "sort": "asc", "limit": "50000"},
        )
        url = (
            f"{self.api_base}/v2/aggs/ticker/{ticker}/range/"
            f"{multiplier}/{timespan}/{start.isoformat()}/{end.isoformat()}?{query}"
        )
        base = httpx.URL(url)
        rows: list[dict[str, object]] = []
        for _page in range(_MAX_PAGES):
            _check_stop(stop)
            result = self._request("GET", url, stop)
            if result.status == 404:
                return rows
            if result.status != 200 or not _status_ok(result.payload):
                raise _failure(result, "Massive 行情暂不可用")
            payload = _object(result.payload) or {}
            rows.extend(_bars(payload.get("results"), period, start, end))
            nxt = payload.get("next_url")
            if not isinstance(nxt, str) or not nxt:
                return rows
            try:
                next_page = httpx.URL(url).join(nxt)
            except (httpx.InvalidURL, ValueError) as error:
                raise DataError(
                    "DATA_SOURCE_UNAVAILABLE", "Massive 返回的分页地址无效。"
                ) from error
            if next_page.userinfo or (
                next_page.scheme,
                next_page.host,
                next_page.port,
            ) != (base.scheme, base.host, base.port):
                raise DataError(
                    "DATA_SOURCE_UNAVAILABLE",
                    "Massive 分页地址与 API 地址的来源不一致。",
                )
            url = str(next_page)
        raise DataError("DATA_SOURCE_UNAVAILABLE", "Massive 分页超过上限。")

    def _require_config(self) -> None:
        if not self._api_key:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "未配置 Massive API Key。")

    def _request(
        self, method: str, url: str, stop: threading.Event | None
    ) -> HttpResult:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        last: Exception | None = None
        for attempt in range(3):
            _check_stop(stop)
            self.bucket.acquire(stop)
            try:
                result = self._sender(method, url, headers, None)
            except Exception as error:
                last = error
                if attempt == 2:
                    break
                _wait(self._sleep, 0.25 * (attempt + 1), stop)
                continue
            if result.status in {429, 502, 503, 504} and attempt < 2:
                _wait(self._sleep, 0.25 * (attempt + 1), stop)
                continue
            return result
        logger.warning("massive request failed", exc_info=last)
        raise DataError("DATA_SOURCE_UNAVAILABLE", "Massive 行情暂不可用") from last

    def _http_send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> HttpResult:
        with self._lock:
            if self._http is None:
                self._http = httpx.Client(timeout=httpx.Timeout(20.0, connect=5.0))
            http = self._http
        response = http.request(method, url, headers=headers, content=body)
        try:
            payload = cast(object, response.json())
        except ValueError:
            payload = {"error": response.text[:500]}
        lowered = {key.lower(): value for key, value in response.headers.items()}
        return HttpResult(response.status_code, lowered, payload)


def _months(start: date, end: date) -> list[tuple[date, date]]:
    spans: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        if cursor.month == 12:
            month_end = date(cursor.year, 12, 31)
        else:
            month_end = date(cursor.year, cursor.month + 1, 1) - timedelta(days=1)
        span_end = min(month_end, end)
        spans.append((cursor, span_end))
        cursor = span_end + timedelta(days=1)
    return spans


def _bars(
    value: object, period: Period, start: date, end: date
) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    rows: list[dict[str, object]] = []
    for item in cast(list[object], value):
        record = _object(item)
        if record is None:
            continue
        stamped = _time_key(record.get("t"), period)
        if stamped is None:
            continue
        day = date.fromisoformat(stamped[:10])
        if day < start or day > end:
            continue
        rows.append(
            {
                "time_key": stamped
                if period == "5m"
                else f"{day.isoformat()} 00:00:00",
                "open": record.get("o"),
                "high": record.get("h"),
                "low": record.get("l"),
                "close": record.get("c"),
                "volume": record.get("v"),
            }
        )
    return rows


def _time_key(value: object, period: Period) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        millis = int(value)
    except (TypeError, ValueError):
        return None
    if millis <= 0:
        return None
    instant = datetime.fromtimestamp(millis / 1000, ET).replace(microsecond=0)
    if period == "1d":
        if instant.hour == 21 and instant.minute == 0:
            day = next_session(instant.date() + timedelta(days=1))
        else:
            day = instant.date()
            if not is_session(day):
                day = next_session(day)
        return f"{day.isoformat()} 00:00:00"
    bounds = rth_bounds(instant.date())
    if bounds is None:
        return None
    opened, closed = bounds
    if not (opened <= instant.time() < closed):
        return None
    return instant.strftime("%Y-%m-%d %H:%M:%S")


def _object(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return None


def _status_ok(payload: object) -> bool:
    body = _object(payload)
    if body is None:
        return False
    status = str(body.get("status") or "OK").upper()
    return status in {"OK", "DELAYED"}


def _failure(result: HttpResult, fallback: str) -> DataError:
    message = _message(result.payload) or fallback
    if result.status == 401 or "unknown api key" in message.lower():
        return DataError("DATA_SOURCE_UNAVAILABLE", "Massive API Key 无效。")
    if result.status == 403 or "not_authorized" in message.lower():
        return DataError("QUOTE_WINDOW", message or "Massive 当前套餐不包含这段行情。")
    return DataError("DATA_SOURCE_UNAVAILABLE", message or fallback)


def _message(payload: object) -> str:
    body = _object(payload)
    if body is None:
        return ""
    for key in ("error", "message"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    status = body.get("status")
    if isinstance(status, str) and status.upper() not in {"OK", "DELAYED"}:
        return status
    return ""


def _check_stop(stop: threading.Event | None) -> None:
    if stop is not None and stop.is_set():
        raise InterruptedError("行情请求已取消。")


def _wait(
    sleep: Callable[[float], None], delay: float, stop: threading.Event | None
) -> None:
    if stop is None:
        sleep(delay)
    else:
        stop.wait(delay)
