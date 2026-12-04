# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from datetime import date, datetime, time, timedelta
from functools import cache

from backtest.data.snapshot import ET
from backtest.strategies.schemas import Period

_CLOSE_GRACE = timedelta(minutes=15)


@cache
def _calendar() -> object:
    import exchange_calendars as calendars

    return calendars.get_calendar("XNYS")


def _day(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def is_session(day: date) -> bool:
    return bool(_calendar().is_session(day.isoformat()))  # type: ignore[attr-defined]


def sessions_between(start: date, end: date) -> tuple[date, ...]:
    if start > end:
        return ()
    raw = _calendar().sessions_in_range(start.isoformat(), end.isoformat())  # type: ignore[attr-defined]
    return tuple(_day(value) for value in raw)


def next_session(day: date) -> date:
    if is_session(day):
        return day
    try:
        return _day(_calendar().date_to_session(day.isoformat(), direction="next"))  # type: ignore[attr-defined]
    except Exception:
        return day


def previous_session(day: date) -> date:
    calendar = _calendar()
    try:
        if is_session(day):
            return _day(calendar.previous_session(day.isoformat()))  # type: ignore[attr-defined]
        return _day(calendar.date_to_session(day.isoformat(), direction="previous"))  # type: ignore[attr-defined]
    except Exception:
        return day


def session_close(day: date) -> datetime:
    close = _calendar().session_close(day.isoformat())  # type: ignore[attr-defined]
    converted = close.tz_convert(ET).to_pydatetime()
    if not isinstance(converted, datetime):
        raise TypeError("session close was not a datetime")
    return converted


def is_early_close(day: date) -> bool:
    close = session_close(day)
    return (close.hour, close.minute) != (16, 0)


def last_closed_session(now: datetime) -> date:
    current = now.astimezone(ET)
    day = current.date()
    if is_session(day) and current >= session_close(day) + _CLOSE_GRACE:
        return day
    return previous_session(day)


def expected_labels(day: date, period: Period) -> tuple[str, ...]:
    if not is_session(day):
        return ()
    if period == "1d":
        return ("16:00",)
    close = session_close(day)
    cursor = datetime.combine(day, time(9, 35), ET)
    end = datetime.combine(day, time(close.hour, close.minute), ET)
    labels: list[str] = []
    while cursor <= end:
        labels.append(cursor.strftime("%H:%M"))
        cursor += timedelta(minutes=5)
    return tuple(labels)


def rth_bounds(day: date) -> tuple[time, time] | None:
    if not is_session(day):
        return None
    close = session_close(day)
    return time(9, 30), time(close.hour, close.minute)
