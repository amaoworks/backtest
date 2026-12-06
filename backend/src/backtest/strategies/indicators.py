from collections import deque
from collections.abc import Iterable, Sequence
from math import fsum, sqrt

from backtest.data.snapshot import Bar

type Series = list[float | None]


def average_series(closes: Sequence[float], period: int) -> Series:
    values: Series = []
    total = 0.0
    for index, close in enumerate(closes):
        total += close
        if index >= period:
            total -= closes[index - period]
        values.append(total / period if index + 1 >= period else None)
    return values


def smoothed_series(
    values: Iterable[float | None], period: int, alpha: float
) -> Series:
    result: Series = []
    count = 0
    total = 0.0
    previous: float | None = None
    for value in values:
        if value is None:
            result.append(None)
            continue
        if previous is None:
            count += 1
            total += value
            if count == period:
                previous = total / period
        else:
            previous += alpha * (value - previous)
        result.append(previous)
    return result


def ema(values: Iterable[float | None], period: int) -> Series:
    return smoothed_series(values, period, 2 / (period + 1))


def rsi(closes: Sequence[float], period: int) -> Series:
    changes = [later - earlier for earlier, later in zip(closes, closes[1:])]
    gains = smoothed_series((max(0, change) for change in changes), period, 1 / period)
    losses = smoothed_series(
        (max(0, -change) for change in changes), period, 1 / period
    )
    values: Series = [None] if closes else []
    for gain, loss in zip(gains, losses):
        if gain is None or loss is None:
            values.append(None)
        elif loss == 0:
            values.append(100.0 if gain else 50.0)
        else:
            values.append(100 - 100 / (1 + gain / loss))
    return values


def bollinger_bands(
    closes: Sequence[float], period: int, deviations: float
) -> tuple[Series, Series, Series]:
    middle = average_series(closes, period)
    upper: Series = []
    lower: Series = []
    # Shift prices by a local reference to keep sum-of-squares stable. Rebase
    # once per window so each close is visited a bounded number of times.
    anchor, total, squares = 0.0, 0.0, 0.0
    for index, close in enumerate(closes):
        if index % period == 0:
            anchor = close
            shifted = [
                value - anchor
                for value in closes[max(0, index - period + 1) : index + 1]
            ]
            total = fsum(shifted)
            squares = fsum(value * value for value in shifted)
        else:
            if index >= period:
                old = closes[index - period] - anchor
                total -= old
                squares -= old * old
            value = close - anchor
            total += value
            squares += value * value
        mean = middle[index]
        if mean is None:
            lower.append(None)
            upper.append(None)
        else:
            spread = deviations * sqrt(max(0, squares / period - (total / period) ** 2))
            lower.append(mean - spread)
            upper.append(mean + spread)
    return upper, middle, lower


def extremum(values: Sequence[float], period: int, *, highest: bool) -> Series:
    candidates: deque[int] = deque()
    result: Series = []
    for index, value in enumerate(values):
        while candidates and candidates[0] <= index - period:
            candidates.popleft()
        while candidates and (
            value >= values[candidates[-1]]
            if highest
            else value <= values[candidates[-1]]
        ):
            candidates.pop()
        candidates.append(index)
        result.append(values[candidates[0]] if index + 1 >= period else None)
    return result


def atr(bars: Sequence[Bar], period: int) -> Series:
    previous = bars[0].open if bars else 0.0
    ranges: list[float] = []
    for bar in bars:
        ranges.append(max(bar.high, previous) - min(bar.low, previous))
        previous = bar.close
    return smoothed_series(ranges, period, 1 / period)


def macd(
    closes: Sequence[float], fast: int, slow: int, signal_period: int
) -> tuple[Series, Series, Series]:
    line = [
        a - b if a is not None and b is not None else None
        for a, b in zip(ema(closes, fast), ema(closes, slow))
    ]
    signal = ema(line, signal_period)
    histogram = [
        a - b if a is not None and b is not None else None for a, b in zip(line, signal)
    ]
    return line, signal, histogram
