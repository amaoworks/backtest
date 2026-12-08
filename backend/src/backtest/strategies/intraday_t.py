from typing import Annotated, Literal

from pydantic import Field

from backtest.data.snapshot import Bar
from backtest.engine.base import BacktestError
from backtest.engine.intraday import simulate_intraday
from backtest.strategies.parameters import ParameterRule, Parameters, StrategyConfig
from backtest.strategies.registry import SummaryPart, define_strategy

POSITION_RULE = ParameterRule(
    "base_shares", "<=", "max_shares", "最高总持股必须大于或等于底仓股数。"
)


class IntradayParameters(Parameters):
    base_shares: Annotated[
        int, Field(title="底仓股数", strict=True, ge=0, le=10000)
    ] = 100
    order_shares: Annotated[
        int, Field(title="每单股数", strict=True, ge=1, le=10000)
    ] = 100
    max_shares: Annotated[
        int, Field(title="最高总持股", strict=True, ge=1, le=20000)
    ] = 200
    entry_cents: Annotated[
        int, Field(title="回落买入（美分）", strict=True, ge=1, le=20000)
    ] = 6
    target_cents: Annotated[
        int, Field(title="反弹止盈（美分）", strict=True, ge=1, le=20000)
    ] = 13
    cost_cents: Annotated[
        float,
        Field(
            title="额外往返成本（美分/股）", strict=True, ge=0, le=1000, multiple_of=0.5
        ),
    ] = 0.0
    fill_rule: Annotated[
        Literal["through", "touch"],
        Field(
            title="限价成交模型",
            json_schema_extra={
                "choice_labels": {"through": "穿过 1 美分", "touch": "触价"}
            },
        ),
    ] = "through"

    parameter_rules = (POSITION_RULE,)


class IntradayT(StrategyConfig[IntradayParameters]):
    id: Literal["intraday_t"] = "intraday_t"
    params: IntradayParameters = Field(default_factory=IntradayParameters)


def validate_sessions(sessions: tuple[tuple[Bar, ...], ...]) -> None:
    if not any(len(day) >= 3 for day in sessions):
        raise BacktestError("VALIDATION_ERROR", "日内做 T 至少需要一天有三根 K 线。")


DEFINITION = define_strategy(
    IntradayT,
    "日内做 T",
    "持有底仓，盘中回落买入、反弹卖出，尾盘恢复底仓。只支持 5 分钟线。",
    simulate_intraday,
    periods=("5m",),
    validate_sessions=validate_sessions,
    benchmark_shares=lambda params, *_: params.base_shares,
    period_error="日内做 T 需要 5 分钟行情。",
    summary=(
        SummaryPart("底仓 {base_shares} · 买-{entry_cents}¢ / 卖+{target_cents}¢"),
    ),
    preset_name="做 T {entry_cents}¢/{target_cents}¢",
)
