from typing import Annotated, Literal

from pydantic import Field

from backtest.engine.base import BenchmarkInfo, RunWindow, Side, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import Signal, Sizing, all_bars, simulate_signals
from backtest.strategies.indicators import Series, average_series
from backtest.strategies.parameters import (
    AllocationPct,
    ParameterRule,
    Parameters,
    StopLossPct,
    StrategyConfig,
    TakeProfitPct,
)
from backtest.strategies.registry import SummaryPart, define_strategy

PERIOD_RULE = ParameterRule("fast", "<", "slow", "短均线周期必须小于长均线周期。")


class SmaParameters(Parameters):
    fast: Annotated[int, Field(title="短均线", strict=True, ge=1, le=499)] = 10
    slow: Annotated[int, Field(title="长均线", strict=True, ge=2, le=500)] = 30
    allocation_pct: AllocationPct = 100.0
    stop_loss_pct: StopLossPct = 0.0
    take_profit_pct: TakeProfitPct = 0.0

    parameter_rules = (PERIOD_RULE,)


class SmaCross(StrategyConfig[SmaParameters]):
    id: Literal["sma_cross"] = "sma_cross"
    params: SmaParameters = Field(default_factory=SmaParameters)


def crosses(fast: Series, slow: Series, index: int) -> Side | None:
    if index == 0:
        return None
    previous_fast, previous_slow = fast[index - 1], slow[index - 1]
    current_fast, current_slow = fast[index], slow[index]
    if (
        previous_fast is None
        or previous_slow is None
        or current_fast is None
        or current_slow is None
    ):
        return None
    if previous_fast <= previous_slow and current_fast > current_slow:
        return "BUY"
    if previous_fast >= previous_slow and current_fast < current_slow:
        return "SELL"
    return None


def build_signal(window: RunWindow, params: SmaParameters) -> Signal:
    closes = tuple(bar.close for bar in all_bars(window))
    fast = average_series(closes, params.fast)
    slow = average_series(closes, params.slow)

    def signal(index: int, holding: bool) -> Side | None:
        side: Side = "SELL" if holding else "BUY"
        return side if crosses(fast, slow, index) == side else None

    return signal


def simulate(
    window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, params: SmaParameters
) -> Simulation:
    signal = build_signal(window, params)
    return simulate_signals(
        window, ledger, benchmark, signal, Sizing(params.allocation_pct), params
    )


DEFINITION = define_strategy(
    SmaCross,
    "双均线交叉",
    "短均线上穿长均线时买入，下穿时卖出。信号在收盘判断，下一根开盘执行。",
    simulate,
    warmup_bars=lambda params: params.slow + 1,
    summary=(
        SummaryPart("MA {fast}/{slow}"),
        SummaryPart("仓位 {allocation_pct}%", omit_default="allocation_pct"),
        SummaryPart("止损 {stop_loss_pct}%", omit_default="stop_loss_pct"),
        SummaryPart("止盈 {take_profit_pct}%", omit_default="take_profit_pct"),
    ),
    preset_name="双均线 {fast}/{slow}",
)
