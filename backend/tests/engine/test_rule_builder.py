from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from typing import Any

import pytest
from pydantic import ValidationError

from backtest.engine.base import RawResult
from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.strategies.indicators import atr, bollinger_bands, ema, macd, rsi
from backtest.strategies.rule_builder import DEFAULT_RULE, RuleBuilder, RuleParameters
from backtest.strategies.schemas import Period

from .samples import candle, scenario
from .test_rules import events, run
from .test_rules import run_case as run_case


def condition(left: Any, op: str, right: Any) -> dict[str, Any]:
    return {"kind": "comparison", "left": left, "op": op, "right": right}


def group(*nodes: dict[str, Any], op: str = "and") -> dict[str, Any]:
    return {"kind": "group", "op": op, "conditions": list(nodes)}


@pytest.mark.parametrize(
    "overrides",
    [
        {"version": True},
        {"version": 1.0},
        {"version": "1"},
        {"version": 2},
        {"unexpected": True},
        {"indicators": [{"type": "sma", "name": "fast", "period": 501}]},
        {"indicators": [{"type": "sma", "name": "fast", "period": "5"}]},
        {
            "indicators": [
                {
                    "type": "macd",
                    "name": "macd",
                    "component": "hist",
                    "fast": 8,
                    "slow": 5,
                    "signal": 2,
                }
            ]
        },
        {"indicators": [{"type": "code", "name": "fast", "period": 5}]},
        {"indicators": [{"type": "close", "name": "fast", "period": 5}]},
        {"indicators": [{"type": "close", "name": "fast"}] * 2},
        {"indicators": [{"type": "close", "name": f"close{i}"} for i in range(17)]},
        {"entry": group(condition(0, "__import__", 1))},
        {"entry": group(condition(0, "<", float("inf")))},
        {"entry": group(condition(True, "<", 1))},
        {"entry": group(condition("1", "<", 2))},
        {"entry": group(condition({"indicator": "missing"}, "<", 1))},
        {"entry": group()},
        {"entry": group(group(group(group(condition(0, "<", 1)))))},
        {"entry": group(*(condition(0, "<", 1) for _ in range(17)))},
        {
            "entry": group(
                *(group(*(condition(0, "<", 1) for _ in range(16))) for _ in range(2))
            )
        },
        {"sizing": {"type": "shares", "value": 1.5}},
        {"sizing": {"type": "cash_pct", "value": 101}},
        {"risk": {"trailing_stop_pct": 100}},
        {"risk": {"max_holding_bars": 0}},
    ],
)
def test_rule_contract_rejects_invalid_json(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RuleParameters.model_validate({**DEFAULT_RULE.model_dump(), **overrides})


def test_rule_version_is_required() -> None:
    params = DEFAULT_RULE.model_dump(exclude={"version"})
    with pytest.raises(ValidationError, match="version"):
        RuleParameters.model_validate(params)


@pytest.mark.parametrize("period", ["1d", "5m"])
def test_rule_engine_parity_and_next_open_execution(period: Period) -> None:
    document = DEFAULT_RULE.model_dump()
    document.update(
        {
            "indicators": [
                {"name": "close", "type": "close"},
                {"name": "avg", "type": "sma", "period": 2},
            ],
            "entry": group(
                condition({"indicator": "close"}, "cross_up", {"indicator": "avg"}),
                group(
                    condition({"indicator": "close"}, ">", 100),
                    condition(1, "<", 0),
                    op="or",
                ),
            ),
            "exit": group(
                condition({"indicator": "close"}, "cross_down", {"indicator": "avg"})
            ),
            "sizing": {"type": "shares", "value": 3},
        }
    )
    strategy = RuleBuilder(params=RuleParameters.model_validate(document))
    market = scenario(
        [
            candle(100),
            candle(99),
            candle(102),
            candle(103, opening=105),
            candle(100),
            candle(99, opening=97),
        ],
        period,
    )
    reference = run(market, strategy, engine=ReferenceEngine())
    native = run(market, strategy, engine=NautilusEngine())
    buys, bought, sells, sold = events(reference)
    assert [event.reason_code for event in events(reference)] == [
        "SIGNAL_ENTRY",
        "NEXT_OPEN_FILL",
        "SIGNAL_EXIT",
        "NEXT_OPEN_FILL",
    ]
    assert [event.quantity for event in events(reference)] == [3] * 4
    assert [buys.price, sells.price] == [102, 100]
    assert bought.price == pytest.approx(105 * 1.0002)
    assert sold.price == pytest.approx(97 * 0.9998)
    assert native.warnings == reference.warnings
    assert native.benchmark == reference.benchmark
    for actual, expected in zip(events(native), events(reference), strict=True):
        assert (
            replace(
                actual,
                price=expected.price,
                fee=expected.fee,
                realized_pnl=expected.realized_pnl,
            )
            == expected
        )
        assert actual.price == pytest.approx(expected.price)
        assert actual.fee == pytest.approx(expected.fee)
        assert actual.realized_pnl == pytest.approx(expected.realized_pnl)
    for actual, expected in zip(native.days, reference.days, strict=True):
        assert actual.date == expected.date
        assert [bar.position for bar in actual.bars] == [
            bar.position for bar in expected.bars
        ]
        assert [bar.pnl_b for bar in actual.bars] == pytest.approx(
            [bar.pnl_b for bar in expected.bars]
        )


def test_or_waits_for_every_operand_and_missing_volume() -> None:
    rule = {
        **DEFAULT_RULE.model_dump(),
        "indicators": [{"name": "avg", "type": "ema", "period": 3}],
        "entry": group(
            condition(1, "<", 2), condition({"indicator": "avg"}, "<", 0), op="or"
        ),
        "exit": group(condition(1, "<", 0)),
    }
    prices = scenario([candle(100)] * 4)
    result = run(
        prices,
        RuleBuilder(params=RuleParameters.model_validate(rule)),
        engine=ReferenceEngine(),
    )
    assert not result.days[0].events and not result.days[1].events
    assert result.days[2].events[0].reason_code == "SIGNAL_ENTRY"
    assert result.days[3].events[0].reason_code == "NEXT_OPEN_FILL"
    missing = deepcopy(rule)
    missing["indicators"] = [{"name": "avg", "type": "volume"}]
    result = run(
        prices,
        RuleBuilder(params=RuleParameters.model_validate(missing)),
        engine=ReferenceEngine(),
    )
    assert not events(result)


@pytest.mark.parametrize(
    "sizing", [{"type": "shares", "value": 1}, {"type": "cash_pct", "value": 100}]
)
@pytest.mark.parametrize("opening", [90, 120])
def test_buy_affordability_is_decided_at_open(
    sizing: dict[str, object], opening: float, run_case: Callable[..., RawResult]
) -> None:
    strategy = RuleBuilder(
        params=RuleParameters.model_validate(
            {
                **DEFAULT_RULE.model_dump(),
                "indicators": [],
                "entry": group(condition(1, ">", 0)),
                "exit": group(condition(0, ">", 1)),
                "sizing": sizing,
            }
        )
    )
    market = scenario([candle(110), candle(opening)])
    submitted, executed = events(run_case(market, strategy, capital=100, slip=0))
    assert submitted.reason_code == "SIGNAL_ENTRY"
    assert executed.order_id == submitted.order_id
    assert executed.price == opening
    if opening == 90:
        assert executed.kind == "fill" and executed.quantity == 1
    else:
        assert executed.kind == "cancel" and executed.reason_code == "INSUFFICIENT_CASH"


@pytest.mark.parametrize(
    ("risk", "reason", "amount"),
    [
        ({"trailing_stop_pct": 5}, "TRAILING_STOP_GAP", 100),
        ({"max_holding_bars": 1}, "MAX_HOLDING_BARS", 100),
    ],
)
def test_rule_exit_risk_applies_after_entry(
    risk: dict[str, float],
    reason: str,
    amount: float,
) -> None:
    rule = {
        **DEFAULT_RULE.model_dump(),
        "indicators": [],
        "entry": group(condition(1, ">", 0)),
        "exit": group(condition(0, ">", 1)),
        "risk": risk,
    }
    strategy = RuleBuilder(params=RuleParameters.model_validate(rule))
    market = scenario(
        [candle(100), candle(105, opening=100, low=98, high=110), candle(100)]
    )
    result = run(market, strategy, slip=0, engine=ReferenceEngine())
    trade_events = events(result)
    assert trade_events[2].reason_code == reason
    assert trade_events[-1].price == amount
    assert trade_events[-1].side == "SELL" and trade_events[-1].kind == "fill"


def test_indicator_values_and_seeding() -> None:
    assert ema([1, 2, 3, 4], 3) == [None, None, 2.0, 3.0]
    assert rsi([1, 2, 3, 2], 2) == [None, None, 100, 50]
    bands = bollinger_bands([10, 10, 7, 10], 3, 2)
    assert [series[2] for series in bands] == pytest.approx(
        [9 + 2 * 2**0.5, 9, 9 - 2 * 2**0.5]
    )
    line, signal, hist = macd([1, 2, 3, 4], 1, 2, 2)
    assert line == [None, 0.5, 0.5, 0.5]
    assert signal == [None, None, 0.5, 0.5]
    assert hist == [None, None, 0.0, 0.0]
    bars = scenario(
        [candle(10, low=9, high=11), candle(15, opening=14, low=13, high=16)]
    ).bars
    assert atr(bars, 2) == [None, 4]
