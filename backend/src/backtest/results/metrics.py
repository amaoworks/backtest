from dataclasses import dataclass
from typing import TypedDict

from backtest.engine.base import DayResult


class FillLocation(TypedDict):
    day: int
    index: int


class OpenPosition(TypedDict):
    quantity: int
    unrealizedPnl: float


class Summary(TypedDict):
    netPnl: float
    netReturn: float
    benchmarkPnl: float
    delta: float
    ddA: float
    ddB: float
    pctA: float
    pctB: float
    closed: int
    wins: int
    winRate: float | None
    maxPosition: int
    totalFees: float
    openPosition: OpenPosition
    realizedPnl: float
    worstDay: str
    lastFill: FillLocation | None


class OverviewDay(TypedDict):
    date: str
    pnlA: float
    pnlB: float
    delta: float
    dailyPnl: float
    dailyDelta: float
    periodDrawA: float
    periodDrawB: float
    fills: int


@dataclass(slots=True)
class Drawdown:
    peak: float = 0
    max_amount: float = 0
    max_percent: float = 0

    def update(self, pnl: float, capital: float) -> float:
        self.peak = max(self.peak, pnl)
        amount = self.peak - pnl
        percent = amount / (capital + self.peak) * 100
        self.max_amount = max(self.max_amount, amount)
        self.max_percent = max(self.max_percent, percent)
        return percent


def calculate_metrics(
    days: tuple[DayResult, ...], capital: float
) -> tuple[Summary, list[OverviewDay]]:
    draw_a, draw_b = Drawdown(), Drawdown()
    last_fill: FillLocation | None = None
    closed = wins = max_position = 0
    fees = realized = previous_pnl = previous_delta = 0.0
    overview: list[OverviewDay] = []

    for day_index, day in enumerate(days):
        percent_a = percent_b = 0.0
        for state in day.bars:
            percent_a = draw_a.update(state.pnl_a, capital)
            percent_b = draw_b.update(state.pnl_b, capital)
            max_position = max(max_position, abs(state.position))
        fills = 0
        for event_index, event in enumerate(day.events):
            if event.kind != "fill":
                continue
            fills += 1
            last_fill = {"day": day_index, "index": event_index}
            fees += event.fee or 0
            if event.realized_pnl is not None:
                closed += 1
                wins += int(event.realized_pnl > 1e-8)
                realized += event.realized_pnl
        last = day.bars[-1]
        delta = last.pnl_b - last.pnl_a
        overview.append(
            {
                "date": day.date.isoformat(),
                "pnlA": last.pnl_a,
                "pnlB": last.pnl_b,
                "delta": delta,
                "dailyPnl": last.pnl_b - previous_pnl,
                "dailyDelta": delta - previous_delta,
                "periodDrawA": percent_a,
                "periodDrawB": percent_b,
                "fills": fills,
            }
        )
        previous_pnl, previous_delta = last.pnl_b, delta

    final = days[-1].bars[-1]
    summary: Summary = {
        "netPnl": final.pnl_b,
        "netReturn": final.pnl_b / capital,
        "benchmarkPnl": final.pnl_a,
        "delta": final.pnl_b - final.pnl_a,
        "ddA": draw_a.max_amount,
        "ddB": draw_b.max_amount,
        "pctA": draw_a.max_percent,
        "pctB": draw_b.max_percent,
        "closed": closed,
        "wins": wins,
        "winRate": wins / closed if closed else None,
        "maxPosition": max_position,
        "totalFees": fees,
        "openPosition": {
            "quantity": final.position,
            "unrealizedPnl": final.pnl_b - realized if final.position else 0,
        },
        "realizedPnl": realized,
        "worstDay": min(overview, key=lambda day: day["dailyPnl"])["date"],
        "lastFill": last_fill,
    }
    return summary, overview
