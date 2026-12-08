from typing import Annotated, Literal

from pydantic import Field

from backtest.engine.base import BenchmarkInfo, RunWindow, Side, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import Signal, Sizing, all_bars, simulate_signals
from backtest.strategies.indicators import bollinger_bands
from backtest.strategies.parameters import PositionParameters, StrategyConfig
from backtest.strategies.registry import define_strategy

BandDeviations = Annotated[
    float, Field(title="标准差倍数", strict=True, ge=0.1, le=10, multiple_of=0.1)
]


class BollingerParameters(PositionParameters):
    period: Annotated[int, Field(title="布林带周期", strict=True, ge=2, le=500)] = 20
    deviations: BandDeviations = 2.0


class Bollinger(StrategyConfig[BollingerParameters]):
    id: Literal["bollinger"] = "bollinger"
    params: BollingerParameters = Field(default_factory=BollingerParameters)


def build_signal(window: RunWindow, params: BollingerParameters) -> Signal:
    closes = tuple(bar.close for bar in all_bars(window))
    _, middle, lower = bollinger_bands(closes, params.period, params.deviations)

    def signal(index: int, holding: bool) -> Side | None:
        mean, floor = middle[index], lower[index]
        if mean is None or floor is None:
            return None
        if not holding and closes[index] < floor:
            return "BUY"
        if holding and closes[index] >= mean:
            return "SELL"
        return None

    return signal


def simulate(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    params: BollingerParameters,
) -> Simulation:
    signal = build_signal(window, params)
    return simulate_signals(
        window, ledger, benchmark, signal, Sizing(params.allocation_pct), params
    )


DEFINITION = define_strategy(
    Bollinger,
    "布林带回归",
    "收盘跌破下轨时买入，回到中轨时卖出，下一根开盘成交。",
    simulate,
    warmup_bars=lambda params: params.period,
)
