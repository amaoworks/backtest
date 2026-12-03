import csv
from datetime import date, datetime, time, timedelta
from functools import cache
from pathlib import Path

from backtest.data.snapshot import ET, Bar, Snapshot
from backtest.strategies.schemas import Period

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "prototype"

type Ohlc = tuple[float, float, float, float]


def candle(
    close: float,
    *,
    opening: float | None = None,
    high: float | None = None,
    low: float | None = None,
) -> Ohlc:
    opening = close if opening is None else opening
    high = max(opening, close) if high is None else high
    low = min(opening, close) if low is None else low
    return opening, high, low, close


def make_bar(
    day: date, label: str, period: Period, prices: Ohlc, volume: float | None = None
) -> Bar:
    close = datetime.combine(day, time.fromisoformat(label), ET)
    if period == "1d":
        opening = close.replace(hour=9, minute=30)
    else:
        opening = close if label == "09:30" else close - timedelta(minutes=5)
    return Bar(
        day,
        int(opening.timestamp()) * 1_000_000_000,
        int(close.timestamp()) * 1_000_000_000,
        label,
        *prices,
        volume=volume,
    )


@cache
def prototype_snapshot(dataset: str) -> Snapshot:
    period: Period = "1d" if dataset == "daily" else "5m"
    bars: list[Bar] = []
    with (FIXTURES / f"{dataset}.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            prices = (
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
            )
            volume = float(row["volume"]) if row["volume"] else None
            bars.append(
                make_bar(
                    date.fromisoformat(row["date"]), row["time"], period, prices, volume
                )
            )
    return Snapshot("US.SPY", period, "none", "prototype", tuple(bars))


def scenario(
    prices: list[Ohlc], period: Period = "1d", day: date = date(2026, 4, 6)
) -> Snapshot:
    if period == "1d":
        bars = tuple(
            make_bar(day + timedelta(days=index), "16:00", period, row)
            for index, row in enumerate(prices)
        )
    else:
        start = datetime.combine(day, time(9, 35))
        bars = tuple(
            make_bar(
                day,
                (start + timedelta(minutes=5 * index)).strftime("%H:%M"),
                period,
                row,
            )
            for index, row in enumerate(prices)
        )
    return Snapshot("US.SPY", period, "none", "prototype", bars)
