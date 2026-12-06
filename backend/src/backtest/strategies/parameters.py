from __future__ import annotations

from dataclasses import dataclass
from operator import ge, gt, le, lt
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Period = Literal["1d", "5m"]
type Comparison = Literal["<", "<=", ">", ">="]

ALL_PERIODS: tuple[Period, ...] = ("1d", "5m")
COMPARISONS = {"<": lt, "<=": le, ">": gt, ">=": ge}

AllocationPct = Annotated[
    float,
    Field(title="单次投入（可用现金 %）", strict=True, ge=1, le=100, multiple_of=0.1),
]
StopLossPct = Annotated[
    float, Field(title="止损（%，0 关闭）", strict=True, ge=0, le=99, multiple_of=0.1)
]
TakeProfitPct = Annotated[
    float, Field(title="止盈（%，0 关闭）", strict=True, ge=0, le=500, multiple_of=0.1)
]


@dataclass(frozen=True)
class ParameterRule:
    left: str
    op: Comparison
    right: str
    message: str

    def validate(self, params: Parameters) -> None:
        if not COMPARISONS[self.op](
            getattr(params, self.left), getattr(params, self.right)
        ):
            raise ValueError(self.message)

    def catalog(self) -> dict[str, str]:
        return {"expr": f"{self.left} {self.op} {self.right}", "message": self.message}


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    parameter_rules: ClassVar[tuple[ParameterRule, ...]] = ()

    @model_validator(mode="after")
    def validate_parameter_rules(self) -> Self:
        for rule in self.parameter_rules:
            rule.validate(self)
        return self


class RiskParameters(Parameters):
    stop_loss_pct: StopLossPct = 0.0
    take_profit_pct: TakeProfitPct = 0.0


class PositionParameters(RiskParameters):
    allocation_pct: AllocationPct = 100.0


class StrategyConfig[P: Parameters](Parameters):
    params: P
