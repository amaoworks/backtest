from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType
from typing import TYPE_CHECKING, cast, get_args

from backtest.strategies.parameters import (
    ALL_PERIODS,
    Parameters,
    Period,
    StrategyConfig,
)

if TYPE_CHECKING:
    from backtest.data.snapshot import Bar
    from backtest.engine.base import BenchmarkInfo, RunWindow, Simulation
    from backtest.engine.execution import Execution, Ledger, ShortSettings


@dataclass(frozen=True)
class SummaryPart:
    text: str
    omit_default: str | None = None


@dataclass(frozen=True)
class StrategyDefinition:
    id: str
    name: str
    description: str
    model: type[Parameters]
    parameter_model: type[Parameters]
    periods: tuple[Period, ...]
    simulate: Callable[[RunWindow, Ledger, BenchmarkInfo, Parameters], Simulation]
    warmup_bars: Callable[[Parameters], int]
    validate_sessions: Callable[[tuple[tuple[Bar, ...], ...]], None]
    benchmark_shares: Callable[[Parameters, Execution, float, float], int | None]
    short_settings: Callable[[Parameters], ShortSettings | None]
    parameter_period_error: Callable[[Parameters, str], str | None]
    period_error: str
    editor: str | None
    default_params: Parameters | None
    summary: tuple[SummaryPart, ...]
    preset_name: str | None


def define_strategy[P: Parameters](
    model: type[StrategyConfig[P]],
    name: str,
    description: str,
    simulate: Callable[[RunWindow, Ledger, BenchmarkInfo, P], Simulation],
    *,
    periods: tuple[Period, ...] = ALL_PERIODS,
    warmup_bars: Callable[[P], int] = lambda _: 0,
    validate_sessions: Callable[[tuple[tuple[Bar, ...], ...]], None] = lambda _: None,
    benchmark_shares: Callable[[P, Execution, float, float], int | None] = (
        lambda *_: None
    ),
    short_settings: Callable[[P], ShortSettings | None] = lambda _: None,
    parameter_period_error: Callable[[P, str], str | None] = lambda *_: None,
    period_error: str = "当前策略不支持所选周期。",
    editor: str | None = None,
    default_params: P | None = None,
    summary: tuple[SummaryPart, ...] = (),
    preset_name: str | None = None,
) -> StrategyDefinition:
    (strategy_id,) = get_args(model.model_fields["id"].annotation)
    parameter_model = model.model_fields["params"].annotation
    assert isinstance(strategy_id, str)
    assert isinstance(parameter_model, type) and issubclass(parameter_model, Parameters)

    def run(
        window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, params: Parameters
    ) -> Simulation:
        return simulate(window, ledger, benchmark, cast(P, params))

    def warmup(params: Parameters) -> int:
        return warmup_bars(cast(P, params))

    def shares(
        params: Parameters, execution: Execution, first_open: float, capital: float
    ) -> int | None:
        return benchmark_shares(cast(P, params), execution, first_open, capital)

    def short(params: Parameters) -> ShortSettings | None:
        return short_settings(cast(P, params))

    def validate_period(params: Parameters, period: str) -> str | None:
        return parameter_period_error(cast(P, params), period)

    return StrategyDefinition(
        strategy_id,
        name,
        description,
        model,
        parameter_model,
        periods,
        run,
        warmup,
        validate_sessions,
        shares,
        short,
        validate_period,
        period_error,
        editor,
        default_params,
        summary,
        preset_name,
    )


@cache
def strategies() -> MappingProxyType[str, StrategyDefinition]:
    from backtest.strategies import (
        bollinger,
        breakout,
        buy_hold,
        composite,
        dca,
        intraday_t,
        rsi_reversion,
        rule_builder,
        sma_cross,
    )

    definitions = (
        buy_hold.DEFINITION,
        sma_cross.DEFINITION,
        intraday_t.DEFINITION,
        rsi_reversion.DEFINITION,
        bollinger.DEFINITION,
        breakout.DEFINITION,
        dca.DEFINITION,
        rule_builder.DEFINITION,
        composite.DEFINITION,
    )
    by_id = {definition.id: definition for definition in definitions}
    if len(by_id) != len(definitions):
        raise RuntimeError("策略 ID 重复。")
    return MappingProxyType(by_id)
