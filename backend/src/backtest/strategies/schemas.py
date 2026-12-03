from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Period = Literal["1d", "5m"]
type StrategyId = Literal["buy_hold", "sma_cross", "intraday_t"]

STRATEGY_NAMES: dict[StrategyId, str] = {
    "buy_hold": "买入持有",
    "sma_cross": "双均线交叉",
    "intraday_t": "日内做 T",
}


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HoldParameters(Parameters):
    pass


class SmaParameters(Parameters):
    fast: Annotated[int, Field(strict=True, ge=1, le=499)] = 10
    slow: Annotated[int, Field(strict=True, ge=2, le=500)] = 30
    allocation_pct: Annotated[
        float, Field(strict=True, ge=1, le=100, multiple_of=0.1)
    ] = 100.0
    stop_loss_pct: Annotated[
        float, Field(strict=True, ge=0, le=99, multiple_of=0.1)
    ] = 0.0
    take_profit_pct: Annotated[
        float, Field(strict=True, ge=0, le=500, multiple_of=0.1)
    ] = 0.0

    @model_validator(mode="after")
    def validate_periods(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError("短均线周期必须小于长均线周期。")
        return self


class IntradayParameters(Parameters):
    base_shares: Annotated[int, Field(strict=True, ge=0, le=10000)] = 100
    order_shares: Annotated[int, Field(strict=True, ge=1, le=10000)] = 100
    max_shares: Annotated[int, Field(strict=True, ge=1, le=20000)] = 200
    entry_cents: Annotated[int, Field(strict=True, ge=1, le=20000)] = 6
    target_cents: Annotated[int, Field(strict=True, ge=1, le=20000)] = 13
    cost_cents: Annotated[float, Field(strict=True, ge=0, le=1000, multiple_of=0.5)] = (
        0.0
    )
    fill_rule: Literal["through", "touch"] = "through"

    @model_validator(mode="after")
    def validate_position_limit(self) -> Self:
        if self.base_shares > self.max_shares:
            raise ValueError("最高总持股必须大于或等于底仓股数。")
        return self


class BuyHold(Parameters):
    id: Literal["buy_hold"] = "buy_hold"
    params: HoldParameters = Field(default_factory=HoldParameters)


class SmaCross(Parameters):
    id: Literal["sma_cross"] = "sma_cross"
    params: SmaParameters = Field(default_factory=SmaParameters)


class IntradayT(Parameters):
    id: Literal["intraday_t"] = "intraday_t"
    params: IntradayParameters = Field(default_factory=IntradayParameters)


type Strategy = Annotated[BuyHold | SmaCross | IntradayT, Field(discriminator="id")]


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
