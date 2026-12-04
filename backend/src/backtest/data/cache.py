from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path

from backtest.data.calendar import (
    last_closed_session,
    previous_session,
    sessions_between,
)
from backtest.data.futu_client import HistoryClient
from backtest.data.normalize import TimeSemantics, normalize_futu_rows
from backtest.data.parquet_io import read_bars, write_bars
from backtest.data.snapshot import Bar
from backtest.db.coverage import CoverageStore
from backtest.strategies.schemas import Period


def load_bars(
    *,
    root: Path,
    store: CoverageStore,
    client: HistoryClient,
    symbol: str,
    period: Period,
    adjustment: str,
    start: date,
    end: date,
    now: datetime,
    time_semantics: TimeSemantics,
    before_fetch: Callable[[], None] | None = None,
) -> tuple[Bar, ...]:
    end = min(end, last_closed_session(now))
    if start > end:
        return ()
    wanted = list(sessions_between(start, end))
    if not wanted:
        return ()
    generation = store.generation(symbol, period, adjustment)
    if generation == 0:
        generation = 1
        covered: set[date] = set()
    else:
        covered = _expand(store.ranges(symbol, period, adjustment, generation))
    missing = [day for day in wanted if day not in covered]
    if not missing:
        return _read(root, symbol, period, adjustment, generation, wanted)
    if before_fetch is not None:
        before_fetch()
    for span_start, span_end in _spans(missing):
        previous = previous_session(span_start)
        overlap = previous if previous in covered else None
        fetched = _fetch(
            client,
            symbol,
            period,
            adjustment,
            overlap or span_start,
            span_end,
            time_semantics,
        )
        if overlap is not None and adjustment == "qfq":
            old = _read(root, symbol, period, adjustment, generation, [overlap])
            new = [bar for bar in fetched if bar.trading_date == overlap]
            if old and new and _changed(old, new):
                refetch_start = min(covered)
                refetch_end = max(wanted)
                refetched = _fetch(
                    client,
                    symbol,
                    period,
                    adjustment,
                    refetch_start,
                    refetch_end,
                    time_semantics,
                )
                generation += 1
                _write(root, symbol, period, adjustment, generation, refetched)
                present = {bar.trading_date for bar in refetched}
                _save(store, symbol, period, adjustment, generation, present, now)
                return _read(root, symbol, period, adjustment, generation, wanted)
        _write(root, symbol, period, adjustment, generation, fetched)
        covered.update(bar.trading_date for bar in fetched)
        _save(store, symbol, period, adjustment, generation, covered, now)
    return _read(root, symbol, period, adjustment, generation, wanted)


def _fetch(
    client: HistoryClient,
    symbol: str,
    period: Period,
    adjustment: str,
    start: date,
    end: date,
    time_semantics: TimeSemantics,
) -> list[Bar]:
    rows = client.history_rows(symbol, start, end, period, adjustment)
    bars = normalize_futu_rows(
        rows,
        symbol=symbol,
        period=period,
        adjustment=adjustment,
        time_semantics=time_semantics,
    )
    return [bar for bar in bars if start <= bar.trading_date <= end]


def _expand(ranges: Sequence[tuple[date, date]]) -> set[date]:
    covered: set[date] = set()
    for start, end in ranges:
        covered.update(sessions_between(start, end))
    return covered


def _spans(days: Sequence[date]) -> list[tuple[date, date]]:
    ordered = sorted(days)
    spans: list[tuple[date, date]] = []
    start = previous = ordered[0]
    for day in ordered[1:]:
        if previous_session(day) == previous:
            previous = day
            continue
        spans.append((start, previous))
        start = previous = day
    spans.append((start, previous))
    return spans


def _changed(old: Sequence[Bar], new: Sequence[Bar]) -> bool:
    previous = {bar.time_label: bar for bar in old}
    current = {bar.time_label: bar for bar in new}
    if previous.keys() != current.keys():
        return True
    for label, bar in previous.items():
        other = current[label]
        for left, right in (
            (bar.open, other.open),
            (bar.high, other.high),
            (bar.low, other.low),
            (bar.close, other.close),
        ):
            if abs(left - right) / max(abs(left), abs(right), 1e-12) > 1e-9:
                return True
    return False


def _year_path(
    root: Path, symbol: str, period: str, adjustment: str, generation: int, year: int
) -> Path:
    return (
        root
        / "cache"
        / "futu"
        / symbol
        / period
        / adjustment
        / f"gen-{generation}"
        / f"{year}.parquet"
    )


def _write(
    root: Path,
    symbol: str,
    period: str,
    adjustment: str,
    generation: int,
    bars: Sequence[Bar],
) -> None:
    grouped: dict[int, list[Bar]] = defaultdict(list)
    for bar in bars:
        grouped[bar.trading_date.year].append(bar)
    for year, chunk in grouped.items():
        path = _year_path(root, symbol, period, adjustment, generation, year)
        existing = read_bars(path) if path.exists() else []
        merged = {bar.ts_close: bar for bar in existing}
        for bar in chunk:
            merged[bar.ts_close] = bar
        write_bars(path, sorted(merged.values(), key=lambda item: item.ts_close))


def _read(
    root: Path,
    symbol: str,
    period: str,
    adjustment: str,
    generation: int,
    days: Sequence[date],
) -> tuple[Bar, ...]:
    wanted = set(days)
    years = {day.year for day in wanted}
    bars: list[Bar] = []
    for year in sorted(years):
        path = _year_path(root, symbol, period, adjustment, generation, year)
        if path.exists():
            bars.extend(bar for bar in read_bars(path) if bar.trading_date in wanted)
    bars.sort(key=lambda bar: bar.ts_close)
    return tuple(bars)


def _save(
    store: CoverageStore,
    symbol: str,
    period: str,
    adjustment: str,
    generation: int,
    days: set[date],
    now: datetime,
) -> None:
    ordered = sorted(days)
    if not ordered:
        store.replace(symbol, period, adjustment, generation, [], now)
        return
    ranges: list[tuple[date, date]] = []
    start = previous = ordered[0]
    for day in ordered[1:]:
        if previous_session(day) == previous:
            previous = day
            continue
        ranges.append((start, previous))
        start = previous = day
    ranges.append((start, previous))
    store.replace(symbol, period, adjustment, generation, ranges, now)
