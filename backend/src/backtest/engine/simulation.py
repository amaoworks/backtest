from backtest.engine.base import BenchmarkInfo, RunWindow, Simulation
from backtest.engine.execution import Execution, Ledger, Match, ShortSettings
from backtest.strategies.registry import strategies
from backtest.strategies.schemas import RunConfig


def prepare_simulation(
    window: RunWindow, config: RunConfig, match: Match | None = None
) -> tuple[BenchmarkInfo, Simulation]:
    execution = Execution(config.fee_bps / 10000, config.slippage_bps / 10000)
    strategy = config.strategy
    definition = strategies()[strategy.id]
    short = definition.short_settings(strategy.params) or ShortSettings()
    ledger = Ledger(
        execution,
        config.capital,
        match,
        initial_margin_pct=short.initial_margin_pct,
        borrow_fee_apr=short.borrow_fee_apr,
    )
    first_open = window.sessions[0][0].open
    shares = definition.benchmark_shares(
        strategy.params, execution, first_open, config.capital
    )
    benchmark = execution.benchmark(
        first_open, config.capital, shares, ledger.margin_rate
    )
    return benchmark, definition.simulate(window, ledger, benchmark, strategy.params)
