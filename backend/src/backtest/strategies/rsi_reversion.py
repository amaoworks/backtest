from typing import Annotated, Literal

from pydantic import Field

from backtest.engine.base import BenchmarkInfo, RunWindow, Side, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import Signal, Sizing, all_bars, simulate_signals
from backtest.strategies.indicators import rsi
from backtest.strategies.parameters import (
    ParameterRule,
    PositionParameters,
    StrategyConfig,
)
from backtest.strategies.registry import define_strategy

THRESHOLDS = ParameterRule("oversold", "<", "overbought", "超卖阈值必须小于超买阈值。")


class RsiParameters(PositionParameters):
    period: Annotated[int, Field(title="RSI 周期", strict=True, ge=2, le=500)] = 14
    oversold: Annotated[
        float, Field(title="超卖阈值", strict=True, ge=0, le=99, multiple_of=0.1)
    ] = 30
    overbought: Annotated[
        float, Field(title="超买阈值", strict=True, ge=1, le=100, multiple_of=0.1)
    ] = 70

    parameter_rules = (THRESHOLDS,)


class RsiReversion(StrategyConfig[RsiParameters]):
    id: Literal["rsi_reversion"] = "rsi_reversion"
    params: RsiParameters = Field(default_factory=RsiParameters)


def build_signal(window: RunWindow, params: RsiParameters) -> Signal:
    values = rsi(tuple(bar.close for bar in all_bars(window)), params.period)

    def signal(index: int, holding: bool) -> Side | None:
        value = values[index]
        if value is None:
            return None
        if not holding and value <= params.oversold:
            return "BUY"
        if holding and value >= params.overbought:
            return "SELL"
        return None

    return signal


def simulate(
    window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, params: RsiParameters
) -> Simulation:
    signal = build_signal(window, params)
    return simulate_signals(
        window, ledger, benchmark, signal, Sizing(params.allocation_pct), params
    )


DEFINITION = define_strategy(
    RsiReversion,
    "RSI 超卖超买",
    "收盘 RSI 达到超卖阈值时买入，达到超买阈值时卖出，下一根开盘成交。",
    simulate,
    warmup_bars=lambda params: params.period + 1,
)
