from typing import Annotated, Literal, Self

from pydantic import (
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from backtest.engine.base import (
    BenchmarkInfo,
    Direction,
    LegRole,
    RunWindow,
    Simulation,
)
from backtest.engine.execution import Execution, Ledger, ShortSettings
from backtest.strategies.bollinger import Bollinger
from backtest.strategies.breakout import Breakout
from backtest.strategies.buy_hold import HoldParameters
from backtest.strategies.parameters import Parameters, StrategyConfig
from backtest.strategies.registry import define_strategy, strategies
from backtest.strategies.rsi_reversion import RsiReversion
from backtest.strategies.rule_builder import RuleBuilder, ShareSizing
from backtest.strategies.sma_cross import SmaCross

type Gate = Literal[
    "always",
    "above_prev_close",
    "below_prev_close",
    "above_session_open",
    "below_session_open",
    "above_sma",
    "below_sma",
]

BasisPoints = Annotated[float, Field(gt=0, le=9900)]


class CashAllocation(Parameters):
    type: Literal["cash_pct"]
    value: Annotated[float, Field(strict=True, gt=0, le=100)]


type Allocation = Annotated[ShareSizing | CashAllocation, Field(discriminator="type")]


class Hold(StrategyConfig[HoldParameters]):
    id: Literal["hold"] = "hold"
    params: HoldParameters = Field(default_factory=HoldParameters)


class TTradeParameters(Parameters):
    model_config = ConfigDict(strict=True)
    trigger_mode: Literal["pullback", "breakout_up"] = "breakout_up"
    entry_bps: BasisPoints = 20
    target_bps: BasisPoints = 35
    stop_bps: Annotated[float, Field(ge=0, le=9900)] = 25
    expire_bars: Annotated[int, Field(ge=1, le=500)] = 3
    fill_rule: Literal["through", "touch"] = "through"
    eod_flatten: bool = False
    cost_cents: Annotated[float, Field(ge=0, le=10000)] = 0


class TTrade(StrategyConfig[TTradeParameters]):
    id: Literal["t_trade"] = "t_trade"
    params: TTradeParameters = Field(default_factory=TTradeParameters)


type LegStrategy = Annotated[
    Hold | TTrade | SmaCross | RsiReversion | Bollinger | Breakout | RuleBuilder,
    Field(discriminator="id"),
]


class CompositeLeg(Parameters):
    model_config = ConfigDict(strict=True)
    id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_]+$", max_length=48)]
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
    ]
    enabled: bool = True
    role: LegRole
    direction: Direction
    allocation: Allocation
    gate: Gate | None = None
    sma_period: Annotated[int, Field(ge=1, le=500)] | None = None
    strategy: LegStrategy

    @property
    def gate_sma_period(self) -> int | None:
        if self.gate in ("above_sma", "below_sma"):
            return self.sma_period or 20
        return None


class CompositeParameters(Parameters):
    model_config = ConfigDict(strict=True)
    version: Literal[1] = 1
    benchmark_mode: Literal["base_leg", "buy_hold"] = "base_leg"
    netting: bool = True
    initial_margin_pct: Annotated[float, Field(ge=50, le=200)] = 100.0
    borrow_fee_apr: Annotated[float, Field(ge=0, le=50)] = 0.0
    legs: Annotated[list[CompositeLeg], Field(min_length=1, max_length=6)]

    @field_validator("version", mode="before")
    @classmethod
    def validate_version(cls, version: object) -> object:
        if type(version) is not int:
            raise ValueError("复合策略版本必须是整数 1。")
        return version

    @model_validator(mode="after")
    def validate_legs(self) -> Self:
        if len({leg.id for leg in self.legs}) != len(self.legs):
            raise ValueError("复合策略的腿 ID 必须唯一。")
        if not any(leg.enabled for leg in self.legs):
            raise ValueError("复合策略至少需要启用一条腿。")
        return self


class Composite(StrategyConfig[CompositeParameters]):
    id: Literal["composite"] = "composite"


def quantity(
    leg: CompositeLeg,
    execution: Execution,
    capital: float,
    price: float,
    margin_rate: float,
    extra: float = 0,
) -> int:
    if isinstance(leg.allocation, ShareSizing):
        return leg.allocation.value
    budget = capital * leg.allocation.value / 100
    if leg.direction == "short":
        return execution.affordable_short(budget, price, margin_rate, extra)
    return execution.affordable(budget, price, extra)


def benchmark_shares(
    params: CompositeParameters, execution: Execution, opening: float, capital: float
) -> int | None:
    if params.benchmark_mode == "buy_hold":
        return None
    base = next(
        (leg for leg in params.legs if leg.enabled and leg.role == "base"), None
    )
    if base is None:
        return None
    short = base.direction == "short"
    price = execution.market("SELL" if short else "BUY", opening)
    size = quantity(base, execution, capital, price, params.initial_margin_pct / 100)
    return -size if short else size


def warmup_bars(params: CompositeParameters) -> int:
    required = 0
    for leg in params.legs:
        if not leg.enabled:
            continue
        required = max(
            required,
            leg.gate_sma_period or 0,
            int(leg.gate in ("above_prev_close", "below_prev_close")),
        )
        if not isinstance(leg.strategy, (Hold, TTrade)):
            required = max(
                required, strategies()[leg.strategy.id].warmup_bars(leg.strategy.params)
            )
    return required


def period_error(params: CompositeParameters, period: str) -> str | None:
    if period == "1d" and any(
        leg.enabled
        and isinstance(leg.strategy, TTrade)
        and leg.strategy.params.eod_flatten
        for leg in params.legs
    ):
        return "做 T 腿的尾盘平仓只支持 5 分钟线。"
    return None


def short_settings(params: CompositeParameters) -> ShortSettings | None:
    if any(leg.enabled and leg.direction == "short" for leg in params.legs):
        return ShortSettings(params.initial_margin_pct, params.borrow_fee_apr)
    return None


def simulate(
    window: RunWindow,
    ledger: Ledger,
    benchmark: BenchmarkInfo,
    params: CompositeParameters,
) -> Simulation:
    from backtest.engine.composite import simulate_composite

    return simulate_composite(window, ledger, benchmark, params)


DEFAULT_COMPOSITE = CompositeParameters(
    legs=[
        CompositeLeg(
            id="base_short",
            name="做空底仓",
            role="base",
            direction="short",
            allocation=ShareSizing(type="shares", value=100),
            strategy=Hold(),
        ),
        CompositeLeg(
            id="upside_t",
            name="上涨端做多 T",
            role="overlay",
            direction="long",
            allocation=ShareSizing(type="shares", value=30),
            strategy=TTrade(),
        ),
    ]
)

DEFINITION = define_strategy(
    Composite,
    "复合策略",
    "组合多条独立做多或做空的策略腿，支持净额撮合和分腿归因。",
    simulate,
    warmup_bars=warmup_bars,
    benchmark_shares=benchmark_shares,
    short_settings=short_settings,
    parameter_period_error=period_error,
    editor="composite",
    default_params=DEFAULT_COMPOSITE,
)
