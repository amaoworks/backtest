from typing import Literal

from pydantic import Field

from backtest.data.snapshot import Bar
from backtest.engine.base import BenchmarkInfo, Event, RunWindow, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import simulate_bars
from backtest.strategies.parameters import Parameters, StrategyConfig
from backtest.strategies.registry import SummaryPart, define_strategy


class HoldParameters(Parameters):
    pass


class BuyHold(StrategyConfig[HoldParameters]):
    id: Literal["buy_hold"] = "buy_hold"
    params: HoldParameters = Field(default_factory=HoldParameters)


def simulate(
    window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, _: HoldParameters
) -> Simulation:
    def on_bar(bar: Bar, index: int, bar_index: int, events: list[Event]) -> None:
        if index == len(window.warmup) and benchmark.position:
            order = ledger.order("BUY", benchmark.price, benchmark.position, bar_index)
            events.append(
                ledger.fill(
                    order,
                    bar_index,
                    benchmark.price,
                    "HOLD_ENTRY",
                    "买入持有，在区间首根开盘建仓。",
                )
            )

    return simulate_bars(window, ledger, benchmark, on_bar)


DEFINITION = define_strategy(
    BuyHold,
    "买入持有",
    "在区间第一根 K 线开盘买入，之后不再交易。",
    simulate,
    summary=(SummaryPart("首根开盘全仓持有"),),
)
