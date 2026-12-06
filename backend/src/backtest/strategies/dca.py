from typing import Annotated, Literal

from pydantic import Field

from backtest.engine.base import BenchmarkInfo, RunWindow, Side, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import Sizing, simulate_signals
from backtest.strategies.parameters import RiskParameters, StrategyConfig
from backtest.strategies.registry import define_strategy


class DcaParameters(RiskParameters):
    interval_bars: Annotated[
        int, Field(title="投入间隔（K 线）", strict=True, ge=1, le=500)
    ] = 5
    amount: Annotated[
        float,
        Field(
            title="每次投入（美元）",
            strict=True,
            ge=0.01,
            le=1_000_000_000,
            multiple_of=0.01,
        ),
    ] = 500


class Dca(StrategyConfig[DcaParameters]):
    id: Literal["dca"] = "dca"
    params: DcaParameters = Field(default_factory=DcaParameters)


def simulate(
    window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, params: DcaParameters
) -> Simulation:
    def signal(index: int, holding: bool) -> Side | None:
        return (
            "BUY" if (index - len(window.warmup)) % params.interval_bars == 0 else None
        )

    return simulate_signals(
        window, ledger, benchmark, signal, Sizing(cash_amount=params.amount), params
    )


DEFINITION = define_strategy(
    Dca,
    "固定金额定投",
    "首根收盘起按固定 K 线间隔安排买入，下一根开盘使用初始资金中的可用余额成交。",
    simulate,
)
