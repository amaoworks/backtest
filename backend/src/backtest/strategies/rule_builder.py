from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, field_validator, model_validator

from backtest.data.snapshot import Bar
from backtest.engine.base import BenchmarkInfo, RunWindow, Side, Simulation
from backtest.engine.execution import Ledger
from backtest.engine.rules import Signal, Sizing, all_bars, simulate_signals
from backtest.strategies.bollinger import BandDeviations
from backtest.strategies.indicators import (
    Series,
    atr,
    average_series,
    bollinger_bands,
    ema,
    extremum,
    macd,
    rsi,
)
from backtest.strategies.parameters import (
    COMPARISONS,
    AllocationPct,
    Comparison,
    Parameters,
    RiskParameters,
    StrategyConfig,
)
from backtest.strategies.registry import define_strategy

MAX_INDICATORS = 16
MAX_DEPTH = 3
MAX_CONDITIONS = 32
MAX_CHILDREN = 16
IndicatorName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,23}$")]
Lookback = Annotated[int, Field(ge=1, le=500)]
Constant = Annotated[float, Field(ge=-1e15, le=1e15, allow_inf_nan=False)]


class RuleModel(Parameters):
    model_config = ConfigDict(strict=True, validate_default=True)


class NamedIndicator(RuleModel):
    name: IndicatorName


class PriceIndicator(NamedIndicator):
    type: Literal["close", "open", "volume"]


class PeriodIndicator(NamedIndicator):
    type: Literal["sma", "ema", "rsi", "atr", "highest", "lowest"]
    period: Lookback


class MacdIndicator(NamedIndicator):
    type: Literal["macd"]
    component: Literal["line", "signal", "hist"]
    fast: Annotated[int, Field(ge=1, le=499)]
    slow: Annotated[int, Field(ge=2, le=500)]
    signal: Lookback

    @model_validator(mode="after")
    def validate_periods(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError("MACD 快线周期必须小于慢线周期。")
        return self


class BollingerIndicator(NamedIndicator):
    type: Literal["bollinger"]
    component: Literal["upper", "middle", "lower"]
    period: Annotated[int, Field(ge=2, le=500)]
    deviations: BandDeviations


type Indicator = Annotated[
    PriceIndicator | PeriodIndicator | MacdIndicator | BollingerIndicator,
    Field(discriminator="type"),
]


class IndicatorReference(RuleModel):
    indicator: IndicatorName


type Operand = Constant | IndicatorReference


class RuleCondition(RuleModel):
    kind: Literal["comparison"]
    op: Comparison | Literal["cross_up", "cross_down"]
    left: Operand
    right: Operand


class ConditionGroup(RuleModel):
    kind: Literal["group"]
    op: Literal["and", "or"]
    conditions: Annotated[
        list[Annotated[RuleCondition | ConditionGroup, Field(discriminator="kind")]],
        Field(min_length=1, max_length=MAX_CHILDREN),
    ]


class CashSizing(RuleModel):
    type: Literal["cash_pct"]
    value: AllocationPct


class ShareSizing(RuleModel):
    type: Literal["shares"]
    value: Annotated[int, Field(ge=1, le=1_000_000)]


class RuleRisk(RiskParameters):
    model_config = ConfigDict(strict=True, validate_default=True)

    trailing_stop_pct: Annotated[float, Field(ge=0, le=99, multiple_of=0.1)] = 0.0
    max_holding_bars: Annotated[int, Field(ge=1, le=50_000)] | None = None


class RuleParameters(RuleModel):
    model_config = ConfigDict(
        json_schema_extra={
            "x-max-depth": MAX_DEPTH,
            "x-max-conditions": MAX_CONDITIONS,
        }
    )

    version: Literal[1]
    indicators: Annotated[list[Indicator], Field(max_length=MAX_INDICATORS)]
    entry: ConditionGroup
    exit: ConditionGroup
    sizing: Annotated[CashSizing | ShareSizing, Field(discriminator="type")]
    risk: RuleRisk

    @field_validator("version", mode="before")
    @classmethod
    def validate_version(cls, version: object) -> object:
        if type(version) is not int:
            raise ValueError("规则版本必须是整数 1。")
        return version

    @model_validator(mode="before")
    @classmethod
    def limit_condition_tree(cls, raw: object) -> object:
        # Reject oversized trees before Pydantic recursively constructs nodes.
        if not isinstance(raw, dict):
            return raw
        stack: list[tuple[object, int]] = [(raw.get("entry"), 1), (raw.get("exit"), 1)]
        count = 0
        while stack:
            node, depth = stack.pop()
            if not isinstance(node, dict):
                continue
            if node.get("kind") == "group":
                if depth > MAX_DEPTH:
                    raise ValueError(f"条件组最多嵌套 {MAX_DEPTH} 层。")
                children = node.get("conditions")
                if isinstance(children, list):
                    if len(children) > MAX_CHILDREN:
                        raise ValueError(f"每个条件组最多 {MAX_CHILDREN} 个子项。")
                    stack.extend((child, depth + 1) for child in children)
            else:
                count += 1
                if count > MAX_CONDITIONS:
                    raise ValueError(f"买入和卖出条件合计最多 {MAX_CONDITIONS} 条。")
        return raw

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        names = {indicator.name for indicator in self.indicators}
        if len(names) != len(self.indicators):
            raise ValueError("指标名称不能重复。")
        for name, _ in references(self):
            if name not in names:
                raise ValueError(f"找不到指标 {name}。")
        return self


class RuleBuilder(StrategyConfig[RuleParameters]):
    id: Literal["rule_builder"] = "rule_builder"
    params: RuleParameters


def iter_conditions(group: ConditionGroup) -> Iterator[RuleCondition]:
    for node in group.conditions:
        if isinstance(node, ConditionGroup):
            yield from iter_conditions(node)
        else:
            yield node


def references(rule: RuleParameters) -> Iterator[tuple[str, bool]]:
    for group in (rule.entry, rule.exit):
        for condition in iter_conditions(group):
            for operand in (condition.left, condition.right):
                if isinstance(operand, IndicatorReference):
                    yield operand.indicator, condition.op in ("cross_up", "cross_down")


def observations(spec: Indicator) -> int:
    if isinstance(spec, PriceIndicator):
        return 1
    if isinstance(spec, MacdIndicator):
        return spec.slow if spec.component == "line" else spec.slow + spec.signal - 1
    if spec.type in ("rsi", "highest", "lowest"):
        return spec.period + 1
    return spec.period


def warmup_bars(rule: RuleParameters) -> int:
    indicators = {indicator.name: indicator for indicator in rule.indicators}
    return max(
        (
            observations(indicators[name]) - 1 + int(crossing)
            for name, crossing in references(rule)
        ),
        default=0,
    )


def indicator_values(
    spec: Indicator, bars: tuple[Bar, ...], closes: tuple[float, ...]
) -> Series:
    match spec.type:
        case "close":
            return list(closes)
        case "open":
            return [bar.open for bar in bars]
        case "volume":
            return [bar.volume for bar in bars]
        case "sma":
            return average_series(closes, spec.period)
        case "ema":
            return ema(closes, spec.period)
        case "rsi":
            return rsi(closes, spec.period)
        case "atr":
            return atr(bars, spec.period)
        case "highest":
            values = extremum(
                tuple(bar.high for bar in bars), spec.period, highest=True
            )
            return [None, *values[:-1]]
        case "lowest":
            values = extremum(
                tuple(bar.low for bar in bars), spec.period, highest=False
            )
            return [None, *values[:-1]]
        case "macd":
            values = macd(closes, spec.fast, spec.slow, spec.signal)
            return values[("line", "signal", "hist").index(spec.component)]
        case "bollinger":
            values = bollinger_bands(closes, spec.period, spec.deviations)
            return values[("upper", "middle", "lower").index(spec.component)]


def evaluate_condition(
    condition: RuleCondition, index: int, series: dict[str, Series]
) -> bool | None:
    def value(operand: Operand, at: int) -> float | None:
        return (
            series[operand.indicator][at]
            if isinstance(operand, IndicatorReference)
            else operand
        )

    left, right = value(condition.left, index), value(condition.right, index)
    if left is None or right is None:
        return None
    if condition.op in ("cross_up", "cross_down"):
        if index == 0:
            return None
        previous_left = value(condition.left, index - 1)
        previous_right = value(condition.right, index - 1)
        if previous_left is None or previous_right is None:
            return None
        if condition.op == "cross_up":
            return previous_left <= previous_right and left > right
        return previous_left >= previous_right and left < right
    return COMPARISONS[condition.op](left, right)


def evaluate_group(
    group: ConditionGroup, index: int, series: dict[str, Series]
) -> bool | None:
    outcomes = []
    for node in group.conditions:
        outcome = (
            evaluate_group(node, index, series)
            if isinstance(node, ConditionGroup)
            else evaluate_condition(node, index, series)
        )
        if outcome is None:
            return None
        outcomes.append(outcome)
    return all(outcomes) if group.op == "and" else any(outcomes)


def build_signal(window: RunWindow, params: RuleParameters) -> Signal:
    bars = all_bars(window)
    closes = tuple(bar.close for bar in bars)
    referenced = {name for name, _ in references(params)}
    values = {
        spec.name: indicator_values(spec, bars, closes)
        for spec in params.indicators
        if spec.name in referenced
    }

    def signal(index: int, holding: bool) -> Side | None:
        group = params.exit if holding else params.entry
        if evaluate_group(group, index, values):
            return "SELL" if holding else "BUY"
        return None

    return signal


def simulate(
    window: RunWindow, ledger: Ledger, benchmark: BenchmarkInfo, params: RuleParameters
) -> Simulation:
    signal = build_signal(window, params)
    sizing = (
        Sizing(cash_pct=params.sizing.value)
        if isinstance(params.sizing, CashSizing)
        else Sizing(shares=params.sizing.value)
    )
    return simulate_signals(
        window,
        ledger,
        benchmark,
        signal,
        sizing,
        params.risk,
        trailing_stop_pct=params.risk.trailing_stop_pct,
        max_holding_bars=params.risk.max_holding_bars,
    )


DEFAULT_RULE = RuleParameters(
    version=1,
    indicators=[
        PeriodIndicator(type="sma", name="fast", period=5),
        PeriodIndicator(type="sma", name="slow", period=20),
    ],
    entry=ConditionGroup(
        kind="group",
        op="and",
        conditions=[
            RuleCondition(
                kind="comparison",
                op="cross_up",
                left=IndicatorReference(indicator="fast"),
                right=IndicatorReference(indicator="slow"),
            ),
        ],
    ),
    exit=ConditionGroup(
        kind="group",
        op="and",
        conditions=[
            RuleCondition(
                kind="comparison",
                op="cross_down",
                left=IndicatorReference(indicator="fast"),
                right=IndicatorReference(indicator="slow"),
            ),
        ],
    ),
    sizing=CashSizing(type="cash_pct", value=100),
    risk=RuleRisk(),
)

DEFINITION = define_strategy(
    RuleBuilder,
    "规则构建器",
    "用指标和条件组设置买卖规则，收盘判断后于下一根开盘成交。",
    simulate,
    warmup_bars=warmup_bars,
    editor="rule_builder",
    default_params=DEFAULT_RULE,
)
