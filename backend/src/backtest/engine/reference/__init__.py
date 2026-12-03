from backtest.data.snapshot import Snapshot
from backtest.engine.base import RawResult, prepare_window
from backtest.engine.simulation import prepare_simulation
from backtest.strategies.schemas import RunConfig


class ReferenceEngine:
    name = "reference"
    version = "1"

    def run(self, snapshot: Snapshot, config: RunConfig) -> RawResult:
        window = prepare_window(snapshot, config)
        benchmark, simulation = prepare_simulation(window, config)
        days = tuple(day for _, day in simulation if day is not None)
        return RawResult(days, benchmark, window.warnings)
