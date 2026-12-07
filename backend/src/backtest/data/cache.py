from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from backtest.data.calendar import (
    expected_labels,
    last_closed_session,
    next_session,
    previous_session,
    sessions_between,
)
from backtest.data.futu_client import HistoryRows
from backtest.data.normalize import TimeSemantics, normalize_futu_rows
from backtest.data.parquet_io import read_bars, write_bars
from backtest.data.snapshot import Bar
from backtest.db.coverage import CoverageStore
from backtest.strategies.schemas import Period


def load_bars(
    *,
    root: Path,
    store: CoverageStore,
    history_rows: HistoryRows,
    symbol: str,
    period: Period,
    adjustment: str,
    start: date,
    end: date,
    now: datetime,
    time_semantics: TimeSemantics,
    before_fetch: Callable[[], None] | None = None,
    namespace: str = "futu",
) -> tuple[Bar, ...]:
    end = min(end, last_closed_session(now))
    if start > end:
        return ()
    wanted = list(sessions_between(start, end))
    if not wanted:
        return ()
    generation = store.generation(symbol, period, adjustment, namespace=namespace)
    if generation == 0:
        generation = 1
        covered: set[date] = set()
    else:
        covered = _expand(
            store.ranges(symbol, period, adjustment, generation, namespace=namespace)
        )
    # The database may have been restored without the cache files.
    cached = _read(
        root,
        symbol,
        period,
        adjustment,
        generation,
        covered.intersection(wanted),
        namespace,
    )
    labels_by_day: dict[date, set[str]] = defaultdict(set)
    for bar in cached:
        labels_by_day[bar.trading_date].add(bar.time_label)
    missing = [
        day
        for day in wanted
        if day not in labels_by_day
        or (
            period == "5m"
            and not labels_by_day[day].issuperset(expected_labels(day, period))
        )
    ]
    if not missing:
        return cached
    covered.difference_update(missing)
    if before_fetch is not None:
        before_fetch()
    for span_start, span_end in _spans(missing):
        previous = previous_session(span_start)
        following = next_session(span_end + timedelta(days=1))
        overlaps: set[date] = (
            {previous, following} & covered if adjustment == "qfq" else set()
        )
        fetched = _fetch(
            history_rows,
            symbol,
            period,
            adjustment,
            min(overlaps | {span_start}),
            max(overlaps | {span_end}),
            time_semantics,
        )
        if overlaps:
            old = _read(
                root, symbol, period, adjustment, generation, overlaps, namespace
            )
            new = [bar for bar in fetched if bar.trading_date in overlaps]
            if _overlap_changed(old, new):
                refetched = _fetch(
                    history_rows,
                    symbol,
                    period,
                    adjustment,
                    min(min(covered), start),
                    max(max(covered), end),
                    time_semantics,
                )
                generation += 1
                _write(
                    root,
                    symbol,
                    period,
                    adjustment,
                    generation,
                    refetched,
                    namespace,
                    replace=True,
                )
                present = {bar.trading_date for bar in refetched}
                _save(
                    store,
                    symbol,
                    period,
                    adjustment,
                    generation,
                    present,
                    now,
                    namespace,
                )
                return tuple(
                    bar for bar in refetched if start <= bar.trading_date <= end
                )
        _write(root, symbol, period, adjustment, generation, fetched, namespace)
        covered.update(bar.trading_date for bar in fetched)
    covered.update(labels_by_day)
    _save(store, symbol, period, adjustment, generation, covered, now, namespace)
    return _read(
        root,
        symbol,
        period,
        adjustment,
        generation,
        covered.intersection(wanted),
        namespace,
    )


def _fetch(
    history_rows: HistoryRows,
    symbol: str,
    period: Period,
    adjustment: str,
    start: date,
    end: date,
    time_semantics: TimeSemantics,
) -> list[Bar]:
    rows = history_rows(symbol, start, end, period, adjustment)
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


def _overlap_changed(old: Sequence[Bar], new: Sequence[Bar]) -> bool:
    old_by_day: dict[date, list[Bar]] = defaultdict(list)
    new_by_day: dict[date, list[Bar]] = defaultdict(list)
    for bar in old:
        old_by_day[bar.trading_date].append(bar)
    for bar in new:
        new_by_day[bar.trading_date].append(bar)
    return any(
        _changed(old_by_day[day], new_by_day[day])
        for day in old_by_day.keys() & new_by_day.keys()
    )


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


def cache_directory(
    root: Path, namespace: str, symbol: str, period: str, adjustment: str
) -> Path:
    folder = Path("futu") if namespace == "futu" else Path("quotes") / namespace
    return root / "cache" / folder / symbol / period / adjustment


def _year_path(
    root: Path,
    symbol: str,
    period: str,
    adjustment: str,
    generation: int,
    year: int,
    namespace: str,
) -> Path:
    return (
        cache_directory(root, namespace, symbol, period, adjustment)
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
    namespace: str,
    *,
    replace: bool = False,
) -> None:
    grouped: dict[int, list[Bar]] = defaultdict(list)
    for bar in bars:
        grouped[bar.trading_date.year].append(bar)
    for year, chunk in grouped.items():
        path = _year_path(root, symbol, period, adjustment, generation, year, namespace)
        existing = read_bars(path) if not replace and path.exists() else []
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
    days: Iterable[date],
    namespace: str,
) -> tuple[Bar, ...]:
    wanted = set(days)
    years = {day.year for day in wanted}
    bars: list[Bar] = []
    for year in sorted(years):
        path = _year_path(root, symbol, period, adjustment, generation, year, namespace)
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
    namespace: str,
) -> None:
    ordered = sorted(days)
    if not ordered:
        store.replace(
            symbol, period, adjustment, generation, [], now, namespace=namespace
        )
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
    store.replace(
        symbol, period, adjustment, generation, ranges, now, namespace=namespace
    )
