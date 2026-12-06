from backtest.engine.base import BenchmarkInfo, RunWindow, Simulation
from backtest.engine.execution import Execution, Ledger, Match
from backtest.strategies.registry import strategies
from backtest.strategies.schemas import RunConfig


def prepare_simulation(
    window: RunWindow, config: RunConfig, match: Match | None = None
) -> tuple[BenchmarkInfo, Simulation]:
    execution = Execution(config.fee_bps / 10000, config.slippage_bps / 10000)
    ledger = Ledger(execution, config.capital, match)
    strategy = config.strategy
    definition = strategies()[strategy.id]
    shares = (
        definition.benchmark_shares(strategy.params)
        if definition.benchmark_shares
        else None
    )
    benchmark = execution.benchmark(window.sessions[0][0].open, config.capital, shares)
    return benchmark, definition.simulate(window, ledger, benchmark, strategy.params)
