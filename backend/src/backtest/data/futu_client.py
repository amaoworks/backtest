# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportUnnecessaryCast=false
# time_key 的开始/结束语义尚未用在线 OpenD 实测。调用方必须显式传入
# time_semantics。这里的默认值只是运行配置，不是 SPEC §18 的测量结论。
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol, cast

from backtest.data.errors import DataError
from backtest.strategies.schemas import Period

logger = logging.getLogger(__name__)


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
        self._stamps: deque[float] = deque()

    def acquire(self, stop: threading.Event | None = None) -> None:
        while True:
            _check_stop(stop)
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


class QuoteContext(Protocol):
    def request_history_kline(
        self,
        code: str,
        start: str | None = None,
        end: str | None = None,
        ktype: object = None,
        autype: object = None,
        max_count: int = 1000,
        page_req_key: bytes | None = None,
        extended_time: bool = False,
    ) -> tuple[int, object, object]: ...

    def get_history_kl_quota(self, get_detail: bool = False) -> tuple[int, object]: ...

    def get_stock_basicinfo(
        self,
        market: object,
        stock_type: object = None,
        code_list: list[str] | None = None,
    ) -> tuple[int, object]: ...

    def close(self) -> None: ...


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
        host: str,
        port: int,
        *,
        rate_limit: int = 50,
        context_factory: Callable[[], QuoteContext] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.host = host
        self.port = port
        self.bucket = TokenBucket(rate_limit, 30, monotonic=monotonic, sleep=sleep)
        self._factory = context_factory or self._open
        self._context: QuoteContext | None = None
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()
        self._symbol_cache: dict[str, tuple[float, SymbolInfo]] = {}
        self._symbol_ttl_seconds = 300.0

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
        from futu import AuType, KLType

        ktype = KLType.K_DAY if period == "1d" else KLType.K_5M
        autype = AuType.NONE if adjustment == "none" else AuType.QFQ
        rows: list[dict[str, object]] = []
        page_key: bytes | None = None
        while True:
            self.bucket.acquire(stop)
            logger.info(
                "futu history kline",
                extra={
                    "symbol": code,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                },
            )
            ret, data, next_key = self._retry(
                lambda: self._context_or_open().request_history_kline(
                    code,
                    start=start.isoformat(),
                    end=end.isoformat(),
                    ktype=ktype,
                    autype=autype,
                    max_count=1000,
                    page_req_key=page_key,
                    extended_time=False,
                ),
                stop=stop,
            )
            self._raise_ret(ret, data)
            rows.extend(_frame_rows(data))
            if not next_key:
                return rows
            if not isinstance(next_key, bytes):
                raise DataError("DATA_SOURCE_UNAVAILABLE", "富途返回了无效的分页键。")
            page_key = next_key

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        ret, data = self._retry(
            lambda: self._context_or_open().get_history_kl_quota(True), stop=stop
        )
        self._raise_ret(ret, data)
        parts = _objects(data)
        if len(parts) < 2:
            raise DataError("DATA_SOURCE_UNAVAILABLE", "富途额度响应无法解析。")
        return Quota(
            _as_int(parts[0]),
            _as_int(parts[1]),
            _quota_symbols(parts[2] if len(parts) > 2 else ()),
        )

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        snapshot = self.quota(stop=stop)
        if snapshot.remaining > 0 or code in snapshot.symbols or code in known_symbols:
            return
        raise DataError("FUTU_QUOTA_EXCEEDED", "富途历史 K 线额度已用完")

    def symbol(self, code: str) -> SymbolInfo:
        from futu import Market, SecurityType

        with self._lock:
            now = self._monotonic()
            cached = self._symbol_cache.get(code)
            if cached is not None and now - cached[0] < self._symbol_ttl_seconds:
                return cached[1]
            last_error = "富途没有返回该代码。"
            for stock_type in (SecurityType.STOCK, SecurityType.ETF):
                ret, data = self._retry(
                    lambda stock_type=stock_type: (
                        self._context_or_open().get_stock_basicinfo(
                            Market.US, stock_type, [code]
                        )
                    )
                )
                if ret != 0:
                    last_error = str(data)
                    if _permission(last_error):
                        raise DataError(
                            "FUTU_PERMISSION_DENIED", "富途账号没有该标的的行情权限"
                        )
                    continue
                rows = _frame_rows(data)
                matched = next(
                    (row for row in rows if str(row.get("code", code)) == code), None
                )
                if matched is None and rows:
                    matched = rows[0]
                if matched is None:
                    continue
                listing = matched.get("listing_date")
                info = SymbolInfo(
                    code,
                    str(matched.get("name") or code),
                    str(matched.get("stock_type") or stock_type),
                    None if listing in (None, "") else str(listing)[:10],
                )
                self._symbol_cache[code] = (self._monotonic(), info)
                return info
            if _permission(last_error):
                raise DataError(
                    "FUTU_PERMISSION_DENIED", "富途账号没有该标的的行情权限"
                )
            raise DataError("DATA_SOURCE_UNAVAILABLE", last_error)

    def close(self) -> None:
        if self._context is not None:
            self._context.close()
            self._context = None

    def _context_or_open(self) -> QuoteContext:
        if self._context is None:
            self._context = self._factory()
        return self._context

    def _open(self) -> QuoteContext:
        from futu import OpenQuoteContext

        context = OpenQuoteContext(
            host=self.host, port=self.port, is_async_connect=True
        )
        context.set_sync_query_connect_timeout(10)
        return cast(QuoteContext, context)

    def _retry(
        self,
        call: Callable[[], tuple[object, ...]],
        *,
        stop: threading.Event | None = None,
    ) -> tuple[object, ...]:
        delay = 1.0
        last: Exception | None = None
        for _attempt in range(3):
            _check_stop(stop)
            try:
                return call()
            except DataError:
                raise
            except Exception as error:
                last = error
                self.close()
                if stop is None:
                    self._sleep(delay)
                else:
                    stop.wait(delay)
                delay *= 2
        raise DataError("DATA_SOURCE_UNAVAILABLE", "富途行情服务暂不可用") from last

    def _raise_ret(self, ret: object, data: object) -> None:
        if ret == 0:
            return
        message = str(data)
        if _permission(message):
            raise DataError(
                "FUTU_PERMISSION_DENIED", "富途账号没有该标的或周期的行情权限"
            )
        if "额度" in message or "quota" in message.lower():
            raise DataError("FUTU_QUOTA_EXCEEDED", "富途历史 K 线额度已用完")
        raise DataError("DATA_SOURCE_UNAVAILABLE", message or "富途行情服务暂不可用")


def _check_stop(stop: threading.Event | None) -> None:
    if stop is not None and stop.is_set():
        raise InterruptedError("富途请求已取消。")


def _objects(value: object) -> list[object]:
    if isinstance(value, tuple | list):
        return [entry for entry in cast(tuple[object, ...] | list[object], value)]
    return []


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise DataError("DATA_SOURCE_UNAVAILABLE", "富途额度响应无法解析。")
    return int(value)


def recent_symbol_window(now_date: date) -> date:
    return now_date - timedelta(days=30)


def _permission(message: str) -> bool:
    lowered = message.lower()
    return "权限" in message or "permission" in lowered or "no right" in lowered


def _quota_symbols(detail: object) -> frozenset[str]:
    found: set[str] = set()
    if isinstance(detail, list | tuple):
        for item in cast(tuple[object, ...] | list[object], detail):
            if isinstance(item, str):
                found.add(item)
            elif isinstance(item, dict):
                record = cast(dict[object, object], item)
                for key in ("code", "symbol", "security"):
                    value = record.get(key)
                    if isinstance(value, str):
                        found.add(value)
    return frozenset(found)


def _frame_rows(data: object) -> list[dict[str, object]]:
    if isinstance(data, list):
        return [
            cast(dict[str, object], dict(cast(dict[object, object], row)))
            for row in cast(list[object], data)
            if isinstance(row, dict)
        ]
    to_dict = getattr(data, "to_dict", None)
    if callable(to_dict):
        records = cast(object, to_dict(orient="records"))
        if isinstance(records, list):
            return [
                cast(dict[str, object], dict(cast(dict[object, object], row)))
                for row in cast(list[object], records)
                if isinstance(row, dict)
            ]
    return []
