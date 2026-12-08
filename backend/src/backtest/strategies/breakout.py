from typing import Annotated, Literal

from pydantic import Field

from backtest.engine.base import BenchmarkInfo, RunWindow, Side, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import Signal, Sizing, all_bars, simulate_signals
from backtest.strategies.indicators import extremum
from backtest.strategies.parameters import PositionParameters, StrategyConfig
from backtest.strategies.registry import define_strategy


class BreakoutParameters(PositionParameters):
    period: Annotated[int, Field(title="通道周期", strict=True, ge=1, le=500)] = 20


class Breakout(StrategyConfig[BreakoutParameters]):
    id: Literal["breakout"] = "breakout"
    params: BreakoutParameters = Field(default_factory=BreakoutParameters)


def build_signal(window: RunWindow, params: BreakoutParameters) -> Signal:
    bars = all_bars(window)
    highs = extremum(tuple(bar.high for bar in bars), params.period, highest=True)
    lows = extremum(tuple(bar.low for bar in bars), params.period, highest=False)

    def signal(index: int, holding: bool) -> Side | None:
        if index < params.period:
            return None
        close = bars[index].close
        limit = lows[index - 1] if holding else highs[index - 1]
        if limit is not None:
            if holding and close < limit:
                return "SELL"
            if not holding and close > limit:
                return "BUY"
        return None

    return signal


def simulate(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    params: BreakoutParameters,
) -> Simulation:
    signal = build_signal(window, params)
    return simulate_signals(
        window, ledger, benchmark, signal, Sizing(params.allocation_pct), params
    )


DEFINITION = define_strategy(
    Breakout,
    "唐奇安通道突破",
    "收盘突破此前 N 根的最高价买入、跌破最低价卖出，下一根开盘成交。",
    simulate,
    warmup_bars=lambda params: params.period,
)
