from datetime import date
from functools import reduce
from operator import or_
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, Self

from pydantic import Field, model_validator

from backtest.strategies.buy_hold import BuyHold as BuyHold
from backtest.strategies.buy_hold import HoldParameters as HoldParameters
from backtest.strategies.intraday_t import IntradayParameters as IntradayParameters
from backtest.strategies.intraday_t import IntradayT as IntradayT
from backtest.strategies.parameters import Parameters
from backtest.strategies.parameters import Period as Period
from backtest.strategies.registry import strategies
from backtest.strategies.sma_cross import SmaCross as SmaCross
from backtest.strategies.sma_cross import SmaParameters as SmaParameters

_registry = strategies()
STRATEGY_NAMES = {key: definition.name for key, definition in _registry.items()}

if TYPE_CHECKING:
    type StrategyId = str

    class Strategy(Protocol):
        @property
        def id(self) -> str: ...

        @property
        def params(self) -> Parameters: ...
else:
    type StrategyId = Literal[tuple(_registry)]
    type Strategy = Annotated[
        reduce(or_, (definition.model for definition in _registry.values())),
        Field(discriminator="id"),
    ]


class RunConfig(Parameters):
    start: date
    end: date
    capital: Annotated[
        float, Field(strict=True, ge=1, le=1_000_000_000, multiple_of=0.01)
    ]
    fee_bps: Annotated[float, Field(strict=True, ge=0, le=100, multiple_of=0.1)] = 1.0
    slippage_bps: Annotated[
        float, Field(strict=True, ge=0, le=100, multiple_of=0.1)
    ] = 2.0
    label: Annotated[str | None, Field(max_length=48)] = None
    strategy: Strategy

    @model_validator(mode="after")
    def validate_dates(self) -> Self:
        if self.start > self.end:
            raise ValueError("开始日期必须早于或等于结束日期。")
        return self
