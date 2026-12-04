from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from backtest.data.calendar import session_close
from backtest.data.errors import DataError
from backtest.data.snapshot import ET, Bar
from backtest.strategies.schemas import Period

type TimeSemantics = Literal["bar_start", "bar_end"]


def parse_number(value: object) -> float:
    if isinstance(value, bool) or value is None:
        raise TypeError
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        return float(value)
    return float(str(value))


def _finite_price(value: object, field: str, where: str) -> float:
    try:
        price = parse_number(value)
    except (TypeError, ValueError):
        raise DataError("DATA_INSUFFICIENT", f"{where} 的 {field} 不是数字。") from None
    if (
        price <= 0
        or price > 1_000_000_000
        or price != price
        or abs(price) == float("inf")
    ):
        raise DataError(
            "DATA_INSUFFICIENT", f"{where} 的 {field} 必须是不超过 1e9 的有限正数。"
        )
    return price


def _volume(value: object, where: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        volume = parse_number(value)
    except (TypeError, ValueError):
        raise DataError("DATA_INSUFFICIENT", f"{where} 的 volume 不是数字。") from None
    if volume < 0 or volume != volume or abs(volume) == float("inf"):
        raise DataError("DATA_INSUFFICIENT", f"{where} 的 volume 不能为负。")
    return volume


def _ohlc(
    row: Mapping[str, object], where: str
) -> tuple[float, float, float, float, float | None]:
    prices = {
        name: _finite_price(row.get(name), name, where)
        for name in ("open", "high", "low", "close")
    }
    if prices["low"] > min(prices["open"], prices["close"]) or prices["high"] < max(
        prices["open"], prices["close"]
    ):
        raise DataError(
            "DATA_INSUFFICIENT", f"{where} 的最高价或最低价与开收盘不一致。"
        )
    return (
        prices["open"],
        prices["high"],
        prices["low"],
        prices["close"],
        _volume(row.get("volume"), where),
    )


def _clock(value: object, zone: ZoneInfo) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        raise DataError("DATA_INSUFFICIENT", "K 线缺少时间。")
    text = value.strip()
    if len(text) == 10:
        return None
    if len(text) == 16:
        text = f"{text}:00"
    if len(text) != 19 or text[10] != " ":
        raise DataError("DATA_INSUFFICIENT", f"无法解析时间 {value}。")
    day = datetime.fromisoformat(text[:10]).date()
    clock = datetime.strptime(text[11:], "%H:%M:%S").time()
    return datetime.combine(day, clock, zone)


def normalize_futu_rows(
    rows: Sequence[Mapping[str, object]],
    *,
    symbol: str,
    period: Period,
    adjustment: str,
    time_semantics: TimeSemantics,
    timezone: str = "America/New_York",
) -> tuple[Bar, ...]:
    del symbol, adjustment
    zone = ZoneInfo(timezone)
    bars: list[Bar] = []
    for index, row in enumerate(rows, start=1):
        where = f"富途第 {index} 行 {row.get('time_key', '')}"
        prices = _ohlc(row, where)
        if period == "1d":
            trading = datetime.fromisoformat(str(row.get("time_key", ""))[:10]).date()
            close = (
                session_close(trading) if _is_session(trading) else _sixteen(trading)
            )
            opened = close.replace(hour=9, minute=30, second=0, microsecond=0)
            bars.append(
                Bar(
                    trading,
                    int(opened.timestamp() * 1_000_000_000),
                    int(close.timestamp() * 1_000_000_000),
                    "16:00",
                    *prices,
                )
            )
            continue
        parsed = _clock(row.get("time_key"), zone)
        if parsed is None:
            raise DataError("DATA_INSUFFICIENT", f"{where} 的分时时间不完整。")
        instant = parsed.astimezone(ET)
        close = (
            instant + timedelta(minutes=5) if time_semantics == "bar_start" else instant
        )
        opened = close - timedelta(minutes=5)
        bars.append(
            Bar(
                close.date(),
                int(opened.timestamp() * 1_000_000_000),
                int(close.timestamp() * 1_000_000_000),
                close.strftime("%H:%M"),
                *prices,
            )
        )
    return tuple(bars)


def _is_session(day: date) -> bool:
    from backtest.data.calendar import is_session

    return is_session(day)


def _sixteen(day: date) -> datetime:
    return datetime.combine(day, time(16, 0), ET)
