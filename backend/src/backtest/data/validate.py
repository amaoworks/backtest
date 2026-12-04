from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from backtest.data.calendar import (
    expected_labels,
    is_session,
    last_closed_session,
    next_session,
    previous_session,
    sessions_between,
)
from backtest.data.errors import DataError
from backtest.data.snapshot import Bar
from backtest.strategies.schemas import Period


@dataclass(frozen=True, slots=True)
class PreparedMarket:
    bars: tuple[Bar, ...]
    start: date
    end: date
    warnings: tuple[str, ...]


def snap_range(
    start: date, end: date, now: datetime
) -> tuple[date, date, tuple[str, ...]]:
    warnings: list[str] = []
    snapped_start = start
    snapped_end = end
    if not is_session(start):
        snapped_start = next_session(start)
        warnings.append(
            f"开始日 {start.isoformat()} 不是交易日，已调整为 {snapped_start.isoformat()}。"
        )
    if not is_session(end):
        snapped_end = previous_session(end)
        warnings.append(
            f"结束日 {end.isoformat()} 不是交易日，已调整为 {snapped_end.isoformat()}。"
        )
    closed = last_closed_session(now)
    if snapped_end > closed:
        warnings.append(
            f"结束日晚于最后完整收盘的交易日，已调整为 {closed.isoformat()}。"
        )
        snapped_end = closed
    if snapped_start > snapped_end:
        raise DataError("DATA_INSUFFICIENT", "调整后的区间没有交易日。")
    return snapped_start, snapped_end, tuple(warnings)


def prepare_market(
    bars: Sequence[Bar],
    *,
    period: Period,
    start: date,
    end: date,
    now: datetime,
) -> PreparedMarket:
    snapped_start, snapped_end, warnings = snap_range(start, end, now)
    notes = list(warnings)
    in_range = [bar for bar in bars if snapped_start <= bar.trading_date <= snapped_end]
    sessions = set(sessions_between(snapped_start, snapped_end))
    kept: list[Bar] = []
    dropped = 0
    for bar in in_range:
        labels = expected_labels(bar.trading_date, period)
        if bar.trading_date not in sessions or bar.time_label not in labels:
            dropped += 1
            continue
        kept.append(bar)
    if dropped:
        notes.append(f"已丢弃 {dropped} 根日历外或常规交易时段外的 K 线。")
    kept.sort(key=lambda bar: (bar.trading_date, bar.ts_close))
    seen: set[int] = set()
    for bar in kept:
        if bar.ts_close in seen:
            raise DataError(
                "DATA_INSUFFICIENT",
                f"重复的 K 线结束时间：{bar.trading_date.isoformat()} {bar.time_label}。",
            )
        seen.add(bar.ts_close)

    by_day: dict[date, set[str]] = defaultdict(set)
    for bar in kept:
        by_day[bar.trading_date].add(bar.time_label)

    missing_days: list[date] = []
    missing_bars = 0
    expected = 0
    gap_notes: list[str] = []
    for day in sessions_between(snapped_start, snapped_end):
        labels = expected_labels(day, period)
        expected += len(labels)
        present = by_day.get(day, set())
        if not present:
            missing_days.append(day)
            continue
        absent = [label for label in labels if label not in present]
        if absent:
            missing_bars += len(absent)
            gap_notes.append(f"{day.isoformat()} 缺少 {', '.join(absent)}")
    if missing_days:
        listed = ", ".join(day.isoformat() for day in missing_days)
        raise DataError("DATA_INSUFFICIENT", f"所选区间行情不完整：{listed}")
    if expected and missing_bars / expected > 0.005:
        raise DataError(
            "DATA_INSUFFICIENT",
            f"日内缺失率 {missing_bars / expected:.2%} 超过 0.5%。",
        )
    if missing_bars:
        notes.append(
            f"日内缺口 {missing_bars} 根（缺失率 {missing_bars / expected:.2%}）：{'；'.join(gap_notes)}。"
        )
    return PreparedMarket(tuple(kept), snapped_start, snapped_end, tuple(notes))
