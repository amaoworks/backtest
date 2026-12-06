from dataclasses import replace

from backtest.config import Settings
from backtest.data.snapshot import Snapshot
from backtest.engine.base import Engine, EngineQuantityLimitError, RawResult
from backtest.engine.reference import ReferenceEngine
from backtest.results.builder import BacktestResult, ResultContext, build_result
from backtest.results.metrics import OverviewDay, calculate_metrics
from backtest.strategies.schemas import RunConfig


def selected_engine() -> Engine:
    if Settings().engine == "nautilus":
        from backtest.engine.nautilus import NautilusEngine

        return NautilusEngine()
    return ReferenceEngine()


def run_engine(snapshot: Snapshot, config: RunConfig) -> tuple[Engine, RawResult]:
    engine = selected_engine()
    try:
        return engine, engine.run(snapshot, config)
    except EngineQuantityLimitError as error:
        reference = ReferenceEngine()
        result = reference.run(snapshot, config)
        warning = f"{error}本次回测使用参考引擎。"
        return reference, replace(result, warnings=(*result.warnings, warning))


def run_backtest(
    snapshot: Snapshot, config: RunConfig, context: ResultContext
) -> BacktestResult:
    engine, raw = run_engine(snapshot, config)
    return build_result(raw, snapshot, config, engine, context)


def run_with_overview(
    snapshot: Snapshot, config: RunConfig, context: ResultContext
) -> tuple[BacktestResult, list[OverviewDay]]:
    engine, raw = run_engine(snapshot, config)
    _, overview = calculate_metrics(raw.days, config.capital)
    return build_result(raw, snapshot, config, engine, context), overview
