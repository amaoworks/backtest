import csv
import io
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from backtest.data.calendar import is_session, rth_bounds, session_close
from backtest.data.errors import DataError
from backtest.data.normalize import TimeSemantics, parse_number
from backtest.data.snapshot import ET, Adjustment, Bar

_MAX_BYTES = 15 * 1024 * 1024
_MAX_ROWS = 120_000
_MAX_SESSIONS = 1_500
_MAX_PER_DAY = 10_000
_TIME_FIELDS = ("timestamp", "datetime", "date")


@dataclass(frozen=True, slots=True)
class CsvImport:
    bars: tuple[Bar, ...]
    period: str
    adjustment: Adjustment


def _reject(row: int, message: str) -> DataError:
    return DataError("VALIDATION_ERROR", f"第 {row} 行：{message}", row=row)


def _headers(raw: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for index, name in enumerate(raw):
        key = name.strip().lower()
        if not key:
            raise DataError("VALIDATION_ERROR", "表头存在空列名。")
        if key in found:
            raise DataError("VALIDATION_ERROR", f"表头重复：{key}。")
        found[key] = index
    return found


def _cell(row: list[str], columns: Mapping[str, int], name: str) -> str:
    index = columns.get(name)
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def _price(text: str, row_number: int, field: str) -> float:
    try:
        value = parse_number(text)
    except (TypeError, ValueError):
        raise _reject(row_number, f"{field} 不是数字。") from None
    if (
        value <= 0
        or value > 1_000_000_000
        or value != value
        or abs(value) == float("inf")
    ):
        raise _reject(row_number, f"{field} 必须是不超过 1e9 的有限正数。")
    return value


def _parse_stamp(text: str, zone: ZoneInfo, row_number: int) -> datetime:
    if len(text) == 10:
        day = datetime.fromisoformat(text).date()
        return datetime.combine(day, datetime.min.time(), zone)
    if len(text) == 16:
        text = f"{text}:00"
    if len(text) != 19 or text[10] != " ":
        raise _reject(row_number, f"无法解析时间 {text}。")
    day = datetime.fromisoformat(text[:10]).date()
    clock = datetime.strptime(text[11:], "%H:%M:%S").time()
    return datetime.combine(day, clock, zone)


def parse_csv(
    payload: bytes,
    *,
    symbol: str,
    timezone: str,
    time_semantics: TimeSemantics,
    adjustment: Adjustment,
) -> CsvImport:
    del symbol
    if len(payload) > _MAX_BYTES:
        raise DataError("FILE_TOO_LARGE", "CSV 超过 15 MB。")
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise DataError("VALIDATION_ERROR", "CSV 必须是 UTF-8。") from error
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration as error:
        raise DataError("VALIDATION_ERROR", "CSV 没有表头。") from error
    columns = _headers(header)
    time_field = next((name for name in _TIME_FIELDS if name in columns), None)
    if time_field is None or any(
        name not in columns for name in ("open", "high", "low", "close")
    ):
        raise DataError(
            "VALIDATION_ERROR", "CSV 需要时间列以及 open、high、low、close。"
        )
    zone = ZoneInfo(timezone)
    parsed: list[
        tuple[int, datetime, bool, tuple[float, float, float, float, float | None]]
    ] = []
    for offset, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(parsed) >= _MAX_ROWS:
            raise _reject(offset, "记录数超过 120000 条。")
        stamp_text = _cell(row, columns, time_field)
        extra_time = _cell(row, columns, "time")
        if not stamp_text:
            raise _reject(offset, "缺少时间。")
        date_only = len(stamp_text) == 10
        if date_only and extra_time:
            stamp_text = f"{stamp_text} {extra_time if len(extra_time) == 8 else extra_time + ':00'}"
            date_only = False
        stamp = _parse_stamp(stamp_text, zone, offset)
        open_ = _price(_cell(row, columns, "open"), offset, "open")
        high = _price(_cell(row, columns, "high"), offset, "high")
        low = _price(_cell(row, columns, "low"), offset, "low")
        close = _price(_cell(row, columns, "close"), offset, "close")
        if low > min(open_, close) or high < max(open_, close):
            raise _reject(offset, "最高价或最低价与开收盘不一致。")
        volume_text = _cell(row, columns, "volume")
        volume: float | None = None
        if volume_text:
            try:
                volume = parse_number(volume_text)
            except (TypeError, ValueError):
                raise _reject(offset, "volume 不是数字。") from None
            if volume < 0 or volume != volume or abs(volume) == float("inf"):
                raise _reject(offset, "volume 不能为负。")
        parsed.append((offset, stamp, date_only, (open_, high, low, close, volume)))
    if not parsed:
        raise DataError("VALIDATION_ERROR", "CSV 至少需要一条记录。")
    kinds = {item[2] for item in parsed}
    if len(kinds) != 1:
        raise DataError("VALIDATION_ERROR", "同一文件不能混合日线和分时。")
    daily = parsed[0][2]
    per_day: dict[object, int] = {}
    for row_number, stamp, date_only, _prices in parsed:
        key = stamp.date() if date_only else stamp.astimezone(ET).date()
        per_day[key] = per_day.get(key, 0) + 1
        if per_day[key] > _MAX_PER_DAY:
            raise _reject(row_number, "同一交易日超过 10000 条。")
    if len(per_day) > _MAX_SESSIONS:
        raise DataError("VALIDATION_ERROR", "交易日超过 1500 个。")
    seen: set[datetime] = set()
    bars: list[Bar] = []
    for row_number, stamp, _daily, prices in parsed:
        if stamp in seen:
            raise _reject(row_number, "时间戳重复。")
        seen.add(stamp)
        et = stamp.astimezone(ET)
        if daily:
            trading = stamp.date()
            close = (
                session_close(trading)
                if is_session(trading)
                else _fallback_close(trading)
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
        close = et + timedelta(minutes=5) if time_semantics == "bar_start" else et
        opened = close - timedelta(minutes=5)
        bounds = rth_bounds(close.date())
        label = close.strftime("%H:%M")
        start_label = opened.strftime("%H:%M")
        allowed = bounds is not None and _on_grid(
            label, start_label, time_semantics, bounds
        )
        if not allowed:
            raise _reject(row_number, "分时必须落在美东常规交易时段的 5 分钟网格上。")
        bars.append(
            Bar(
                close.date(),
                int(opened.timestamp() * 1_000_000_000),
                int(close.timestamp() * 1_000_000_000),
                label,
                *prices,
            )
        )
    bars.sort(key=lambda bar: bar.ts_close)
    period = "1d" if daily else "5m"
    return CsvImport(tuple(bars), period, adjustment)


def _fallback_close(day: date) -> datetime:
    return datetime.combine(day, time(16, 0), ET)


def _on_grid(
    label: str,
    start_label: str,
    semantics: TimeSemantics,
    bounds: tuple[time, time],
) -> bool:
    open_clock, close_clock = bounds
    minute = int(label[3:])
    if minute % 5 != 0:
        return False
    if semantics == "bar_end":
        return (
            label >= "09:35"
            and label <= close_clock.strftime("%H:%M")
            and label <= "16:00"
        )
    return (
        start_label >= open_clock.strftime("%H:%M")
        and start_label <= "15:55"
        and label <= close_clock.strftime("%H:%M")
    )
