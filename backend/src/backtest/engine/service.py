from backtest.config import Settings
from backtest.data.snapshot import Snapshot
from backtest.engine.base import Engine
from backtest.engine.reference import ReferenceEngine
from backtest.results.builder import BacktestResult, ResultContext, build_result
from backtest.strategies.schemas import RunConfig


def run_backtest(
    snapshot: Snapshot, config: RunConfig, context: ResultContext
) -> BacktestResult:
    engine: Engine
    if Settings().engine == "nautilus":
        from backtest.engine.nautilus import NautilusEngine

        engine = NautilusEngine()
    else:
        engine = ReferenceEngine()
    return build_result(engine.run(snapshot, config), snapshot, config, engine, context)
