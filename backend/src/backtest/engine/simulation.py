from backtest.engine.base import BenchmarkInfo, RunWindow, Simulation
from backtest.engine.execution import Execution, Ledger, Match
from backtest.engine.intraday import simulate_intraday
from backtest.engine.rules import simulate_rules
from backtest.strategies.schemas import IntradayT, RunConfig, SmaCross


def prepare_simulation(
    window: RunWindow, config: RunConfig, match: Match | None = None
) -> tuple[BenchmarkInfo, Simulation]:
    execution = Execution(config.fee_bps / 10000, config.slippage_bps / 10000)
    ledger = Ledger(execution, config.capital, match)
    strategy = config.strategy
    shares = strategy.params.base_shares if isinstance(strategy, IntradayT) else None
    benchmark = execution.benchmark(window.sessions[0][0].open, config.capital, shares)
    if isinstance(strategy, IntradayT):
        simulation = simulate_intraday(window, ledger, benchmark, strategy.params)
    else:
        params = strategy.params if isinstance(strategy, SmaCross) else None
        simulation = simulate_rules(window, ledger, benchmark, params)
    return benchmark, simulation
