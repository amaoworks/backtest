# Tiingo 日 K 用复权价对应前复权，原始 OHLC 对应不复权。分钟线没有分红复权，只提供不复权。
import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from typing import cast
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx

from backtest.data.calendar import rth_bounds
from backtest.data.errors import DataError
from backtest.data.futu_client import HttpResult, Quota, Sender, SymbolInfo, TokenBucket
from backtest.data.massive_client import vendor_ticker
from backtest.strategies.schemas import Period

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")


def tiingo_ticker(code: str) -> str:
    return vendor_ticker(code).replace(".", "-")


class TiingoQuoteClient:
    def __init__(
        self,
        *,
        api_base: str = "https://api.tiingo.com",
        api_token: str = "",
        rate_limit_per_hour: int = 50,
        sender: Sender | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self._token = api_token.strip()
        self.bucket = TokenBucket(
            max(1, rate_limit_per_hour), 3600, monotonic=monotonic, sleep=sleep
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
        return bool(self._token)

    @property
    def time_semantics(self) -> str:
        return "bar_start"

    def supports(self, period: str, adjustment: str) -> bool:
        if period == "1d" and adjustment in {"none", "qfq"}:
            return True
        return period == "5m" and adjustment == "none"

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
                "Tiingo 的 5 分钟线没有分红复权，不能当作前复权。",
            )
        ticker = quote(tiingo_ticker(code), safe="-")
        if period == "1d":
            query = urlencode(
                {"startDate": start.isoformat(), "endDate": end.isoformat()}
            )
            url = f"{self.api_base}/tiingo/daily/{ticker}/prices?{query}"
            result = self._request("GET", url, stop)
            if result.status == 404:
                return []
            if result.status != 200:
                raise _failure(result, "Tiingo 行情暂不可用")
            return _daily_rows(result.payload, adjustment, start, end)
        columns = "open,high,low,close,volume"
        query = urlencode(
            {
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "resampleFreq": "5min",
                "columns": columns,
            }
        )
        url = f"{self.api_base}/tiingo/equity/intraday/{ticker}/prices?{query}"
        result = self._request("GET", url, stop)
        if result.status == 404:
            return []
        if result.status != 200:
            raise _failure(result, "Tiingo 行情暂不可用")
        return _intraday_rows(result.payload, start, end)

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        self._require_config()
        result = self._request("GET", f"{self.api_base}/api/test", stop)
        if result.status == 200:
            return Quota(0, 0, frozenset())
        raise _failure(result, "Tiingo 行情暂不可用")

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
        ticker = quote(tiingo_ticker(code), safe="-")
        meta = self._request("GET", f"{self.api_base}/tiingo/daily/{ticker}", None)
        if meta.status == 404:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "Tiingo 没有返回该代码。")
        if meta.status != 200:
            raise _failure(meta, "Tiingo 没有返回该代码。")
        body = _object(meta.payload) or {}
        search = self._request(
            "GET",
            f"{self.api_base}/tiingo/utilities/search/{ticker}",
            None,
        )
        stock_type = _asset_type(search.payload, tiingo_ticker(code))
        name = str(body.get("name") or tiingo_ticker(code))
        listed = body.get("startDate")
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

    def _require_config(self) -> None:
        if not self._token:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "未配置 Tiingo API Token。")

    def _request(
        self, method: str, url: str, stop: threading.Event | None
    ) -> HttpResult:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Token {self._token}",
            "Content-Type": "application/json",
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
        logger.warning("tiingo request failed", exc_info=last)
        raise DataError("DATA_SOURCE_UNAVAILABLE", "Tiingo 行情暂不可用") from last

    def _http_send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> HttpResult:
        with self._lock:
            if self._http is None:
                self._http = httpx.Client(timeout=httpx.Timeout(30.0, connect=5.0))
            http = self._http
        response = http.request(method, url, headers=headers, content=body)
        try:
            payload = cast(object, response.json())
        except ValueError:
            payload = {"detail": response.text[:500]}
        lowered = {key.lower(): value for key, value in response.headers.items()}
        return HttpResult(response.status_code, lowered, payload)


def _daily_rows(
    payload: object, adjustment: str, start: date, end: date
) -> list[dict[str, object]]:
    if not isinstance(payload, list):
        return []
    prefix = "adj" if adjustment == "qfq" else ""
    names = {
        "open": f"{prefix}Open" if prefix else "open",
        "high": f"{prefix}High" if prefix else "high",
        "low": f"{prefix}Low" if prefix else "low",
        "close": f"{prefix}Close" if prefix else "close",
        "volume": f"{prefix}Volume" if prefix else "volume",
    }
    rows: list[dict[str, object]] = []
    for item in cast(list[object], payload):
        record = _object(item)
        if record is None:
            continue
        raw_day = record.get("date")
        if not isinstance(raw_day, str) or len(raw_day) < 10:
            continue
        try:
            day = date.fromisoformat(raw_day[:10])
        except ValueError:
            continue
        if day < start or day > end:
            continue
        if record.get(names["close"]) in (None, ""):
            continue
        rows.append(
            {
                "time_key": f"{day.isoformat()} 00:00:00",
                "open": record.get(names["open"]),
                "high": record.get(names["high"]),
                "low": record.get(names["low"]),
                "close": record.get(names["close"]),
                "volume": record.get(names["volume"]),
            }
        )
    return rows


def _intraday_rows(payload: object, start: date, end: date) -> list[dict[str, object]]:
    if not isinstance(payload, list):
        return []
    rows: list[dict[str, object]] = []
    for item in cast(list[object], payload):
        record = _object(item)
        if record is None:
            continue
        instant = _instant(record.get("date"))
        if instant is None:
            continue
        bounds = rth_bounds(instant.date())
        if bounds is None:
            continue
        opened, closed = bounds
        if not (opened <= instant.time() < closed):
            continue
        day = instant.date()
        if day < start or day > end:
            continue
        rows.append(
            {
                "time_key": instant.strftime("%Y-%m-%d %H:%M:%S"),
                "open": record.get("open"),
                "high": record.get("high"),
                "low": record.get("low"),
                "close": record.get("close"),
                "volume": record.get("volume"),
            }
        )
    return rows


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(ET).replace(microsecond=0)


def _asset_type(payload: object, ticker: str) -> str:
    if not isinstance(payload, list):
        return "STOCK"
    for item in cast(list[object], payload):
        record = _object(item)
        if record is None or str(record.get("ticker") or "").upper() != ticker:
            continue
        kind = str(record.get("assetType") or "").lower()
        if kind == "etf":
            return "ETF"
        if kind in {"stock", "equity"}:
            return "STOCK"
        raise DataError("DATA_SOURCE_UNAVAILABLE", "Tiingo 返回的不是股票或 ETF。")
    return "STOCK"


def _object(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return cast(dict[str, object], value)
    return None


def _failure(result: HttpResult, fallback: str) -> DataError:
    message = ""
    body = _object(result.payload)
    if body is not None:
        detail = body.get("detail")
        if isinstance(detail, str):
            message = detail
    if result.status in {401, 403}:
        return DataError("DATA_SOURCE_UNAVAILABLE", "Tiingo API Token 无效。")
    return DataError("DATA_SOURCE_UNAVAILABLE", message or fallback)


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
