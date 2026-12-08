from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from backtest.data.snapshot import Snapshot
from backtest.engine.base import BacktestError, EngineQuantityLimitError, RawResult
from backtest.engine.nautilus import NautilusEngine, adapter
from backtest.engine.reference import ReferenceEngine
from backtest.results.builder import ResultContext, build_result
from backtest.results.metrics import Summary, calculate_metrics
from backtest.strategies.composite import (
    DEFAULT_COMPOSITE,
    Composite,
    CompositeParameters,
)
from backtest.strategies.schemas import Period, RunConfig

from .samples import candle, scenario


def leg(
    leg_id: str,
    direction: str,
    shares: int,
    strategy: str = "hold",
    *,
    params: dict[str, Any] | None = None,
    role: str = "overlay",
    gate: str | None = None,
    sma_period: int | None = None,
) -> dict[str, Any]:
    return {
        "id": leg_id,
        "name": leg_id,
        "role": role,
        "direction": direction,
        "allocation": {"type": "shares", "value": shares},
        "strategy": {"id": strategy, "params": params or {}},
        "gate": gate,
        "sma_period": sma_period,
    }


def config(
    snapshot: Snapshot,
    params: CompositeParameters = DEFAULT_COMPOSITE,
    *,
    capital: float = 60_000,
    fee: float = 1,
    slip: float = 2,
    warmup: int = 0,
) -> RunConfig:
    return RunConfig(
        start=snapshot.bars[warmup].trading_date,
        end=snapshot.bars[-1].trading_date,
        capital=capital,
        fee_bps=fee,
        slippage_bps=slip,
        strategy=Composite(params=params),
    )


def run(snapshot: Snapshot, settings: RunConfig) -> RawResult:
    raw = ReferenceEngine().run(snapshot, settings)
    assert NautilusEngine().run(snapshot, settings) == raw
    return raw


def summary(raw: RawResult, settings: RunConfig) -> Summary:
    brief, _ = calculate_metrics(raw.days, settings.capital)
    assert "legs" in brief
    legs = brief["legs"]
    assert sum(item["netPnl"] for item in legs) == pytest.approx(brief["netPnl"])
    assert sum(item["totalFees"] for item in legs) == pytest.approx(brief["totalFees"])
    assert (
        sum(item["openPosition"]["quantity"] for item in legs)
        == brief["openPosition"]["quantity"]
    )
    return brief


def test_short_base_with_daily_borrow_and_short_benchmark() -> None:
    snapshot = scenario([candle(500), candle(480), candle(490)])
    params = CompositeParameters.model_validate(
        {
            "legs": [leg("stock", "short", 100, role="base")],
            "borrow_fee_apr": 36.5,
        }
    )
    settings = config(snapshot, params)
    raw = run(snapshot, settings)
    expected_fee = (500 + 480 + 490) * 100 * 0.001
    assert [day.bars[-1].borrow_fees for day in raw.days] == pytest.approx(
        [50, 98, expected_fee]
    )
    assert raw.benchmark.position == -100
    assert raw.benchmark.pnl(490) == pytest.approx(985.001)
    assert raw.days[-1].bars[-1].pnl_b == pytest.approx(
        raw.benchmark.pnl(490) - expected_fee
    )

    result = build_result(
        raw,
        snapshot,
        settings,
        ReferenceEngine(),
        ResultContext("composite", "1", datetime(2026, 4, 6, tzinfo=UTC)),
    )
    assert result["labelA"] == "A · 持有相同空头底仓"
    assert result["benchmarkKey"].startswith("-100|")
    assert result["days"][0]["events"][0].get("legId") == "stock"
    assert result["days"][0].get("legEvents", [])[0].get("legName") == "stock"
    brief = summary(raw, settings)
    assert brief["realizedPnl"] == pytest.approx(-expected_fee)
    assert brief.get("legs", [])[0]["totalFees"] == pytest.approx(4.999 + expected_fee)
    assert brief.get("legs", [])[0]["unrealizedPnl"] == pytest.approx(985.001)
    assert brief.get("legs", [])[0]["closed"] == 0


@pytest.mark.parametrize("period", ["1d", "5m"])
@pytest.mark.parametrize(("direction", "position"), [("long", -70), ("short", -130)])
def test_upside_t_reduces_or_adds_to_the_voo_short(
    period: Period, direction: str, position: int
) -> None:
    profit = (
        candle(506, opening=503, low=502)
        if direction == "long"
        else candle(499.5, opening=500.5, low=498, high=501.7)
    )
    snapshot = replace(
        scenario([candle(500), candle(503, opening=500, low=499), profit], period),
        symbol="US.VOO",
    )
    raw_params = DEFAULT_COMPOSITE.model_dump()
    raw_params["legs"][1]["direction"] = direction
    settings = config(
        snapshot, CompositeParameters.model_validate(raw_params), capital=80_000
    )
    raw = run(snapshot, settings)
    assert [state.position for day in raw.days for state in day.bars] == [
        -100,
        position,
        -100,
    ]
    events = [event for day in raw.days for event in day.events]
    assert [(event.side, event.quantity) for event in events] == (
        [("SELL", 100), ("BUY", 30), ("SELL", 30)]
        if direction == "long"
        else [("SELL", 100), ("SELL", 30), ("BUY", 30)]
    )
    assert events[-1].reason_code in ("TAKE_PROFIT_GAP", "TAKE_PROFIT_HIT")
    assert (events[1].realized_pnl is not None) == (direction == "long")
    brief = summary(raw, settings)
    base, overlay = brief.get("legs", [])
    assert base["fills"] == 1 and base["openPosition"]["quantity"] == -100
    assert overlay["fills"] == 2 and overlay["closed"] == overlay["wins"] == 1
    assert overlay["realizedPnl"] > 0


@pytest.mark.parametrize("netting", [True, False])
def test_opposing_sleeves_cross_zero_and_restore_the_base(netting: bool) -> None:
    snapshot = scenario(
        [
            candle(100),
            candle(105, opening=100, low=99),
            candle(103, opening=105, low=101),
            candle(99),
        ]
    )
    params = CompositeParameters.model_validate(
        {
            "netting": netting,
            "borrow_fee_apr": 10,
            "legs": [
                leg("base", "short", 3, role="base"),
                leg("overlay", "long", 8, "t_trade", params={"stop_bps": 0}),
            ],
        }
    )
    settings = config(snapshot, params, capital=1000)
    raw = run(snapshot, settings)
    assert [day.bars[0].position for day in raw.days] == [-3, 5, -3, -3]
    assert raw.days[1].events[0].realized_pnl is not None
    assert raw.days[2].events[0].realized_pnl is not None
    assert raw.days[1].bars[0].borrow_fees == raw.days[0].bars[0].borrow_fees
    assert summary(raw, settings).get("legs", [])[1]["wins"] == 1


def test_netting_avoids_self_trade_and_charges_only_on_portfolio_exposure() -> None:
    snapshot = scenario([candle(500), candle(505)])
    legs = [leg("short", "short", 100, role="base"), leg("long", "long", 100)]
    outcomes: dict[bool, Summary] = {}
    for netting in (True, False):
        params = CompositeParameters.model_validate(
            {
                "legs": legs,
                "netting": netting,
                "borrow_fee_apr": 36.5,
            }
        )
        settings = config(snapshot, params)
        raw = run(snapshot, settings)
        day = raw.days[0]
        assert day.bars[0].position == 0
        assert len(day.events) == (0 if netting else 2)
        assert [event.leg_id for event in day.leg_events] == ["short", "long"]
        assert day.bars[0].borrow_fees == 0
        outcomes[netting] = summary(raw, settings)
    assert outcomes[True]["netPnl"] == outcomes[True]["totalFees"] == 0
    assert outcomes[False]["totalFees"] == pytest.approx(10)
    assert outcomes[False]["netPnl"] == pytest.approx(-30)


def test_multiple_prices_and_extra_costs_are_allocated_to_the_external_remainder() -> (
    None
):
    snapshot = scenario([candle(100), candle(102, opening=100, low=100)])
    params = CompositeParameters.model_validate(
        {
            "borrow_fee_apr": 36.5,
            "legs": [
                leg("base", "short", 10, role="base"),
                leg("buy", "long", 5, "t_trade", params={"entry_bps": 50}),
                leg(
                    "large",
                    "short",
                    8,
                    "t_trade",
                    params={"entry_bps": 75, "cost_cents": 4},
                ),
                leg(
                    "small",
                    "short",
                    2,
                    "t_trade",
                    params={"entry_bps": 100, "cost_cents": 10},
                ),
            ],
        }
    )
    settings = config(snapshot, params, slip=0)
    raw = run(snapshot, settings)
    day = raw.days[-1]
    assert day.bars[0].position == -15
    assert len(day.events) == 1
    event = day.events[0]
    assert event.reason_code == "COMPOSITE_NET_FILL"
    assert event.leg_id is None
    assert (event.side, event.quantity) == ("SELL", 5)
    assert event.price == pytest.approx((3 * 100.75 + 2 * 101) / 5)
    assert event.fee == pytest.approx((3 * 100.75 + 2 * 101) * 0.0001 + 0.06 + 0.10)
    fills = [event for event in day.leg_events if event.kind == "fill"]
    assert fills[0].price == pytest.approx((100.5 + 100.75) / 2)
    assert fills[0].fee == 0
    assert [event.leg_id for event in fills] == ["buy", "large", "small"]
    brief = summary(raw, settings)
    borrow = 15 * 102 * 0.001
    assert brief.get("legs", [])[2]["totalFees"] == pytest.approx(
        3 * (100.75 * 0.0001 + 0.02) + borrow * 8 / 20
    )


def test_rule_and_sma_sleeves_share_gates_and_short_trailing_stop() -> None:
    snapshot = scenario(
        [
            candle(100),
            candle(100),
            candle(102),
            candle(102, opening=103, low=100.5),
            candle(100, opening=102, high=104, low=96),
            candle(98),
        ]
    )

    def group(op: str, threshold: int) -> dict[str, Any]:
        return {
            "kind": "group",
            "op": "and",
            "conditions": [
                {
                    "kind": "comparison",
                    "op": op,
                    "left": {"indicator": "c"},
                    "right": threshold,
                },
            ],
        }

    params = CompositeParameters.model_validate(
        {
            "legs": [
                leg("base", "short", 10, role="base"),
                leg(
                    "sma",
                    "long",
                    5,
                    "sma_cross",
                    params={"fast": 1, "slow": 2},
                    gate="above_prev_close",
                ),
                leg(
                    "rule",
                    "short",
                    5,
                    "rule_builder",
                    gate="above_sma",
                    sma_period=2,
                    params={
                        "version": 1,
                        "indicators": [{"name": "c", "type": "close"}],
                        "entry": group(">", 101),
                        "exit": group("<", 50),
                        "sizing": {"type": "shares", "value": 1},
                        "risk": {"trailing_stop_pct": 2},
                    },
                ),
            ],
        }
    )
    settings = config(snapshot, params, slip=0, warmup=1)
    raw = run(snapshot, settings)
    signal_day, crossing_day, stop_day, exit_day = raw.days[1:]
    assert [event.leg_id for event in signal_day.leg_events] == ["sma", "rule"]
    assert not crossing_day.events
    assert [
        (event.side, event.quantity, event.price) for event in crossing_day.leg_events
    ] == [
        ("BUY", 5, 103),
        ("SELL", 5, 103),
    ]
    assert stop_day.events[0].reason_code == "TRAILING_STOP_HIT"
    assert stop_day.events[0].side == "BUY"
    assert stop_day.events[0].price == pytest.approx(100.5 * 1.02)
    assert exit_day.events[0].side == "SELL"
    assert summary(raw, settings).get("legs", [])[2]["wins"] == 1


@pytest.mark.parametrize(
    ("strategy", "parameters", "closes"),
    [
        ("rsi_reversion", {"period": 2}, [100, 99, 98, 110, 111]),
        ("bollinger", {"period": 3, "deviations": 1}, [100, 100, 90, 95, 100, 102]),
        ("breakout", {"period": 2}, [100, 101, 104, 101, 98, 99]),
    ],
)
def test_existing_signal_entries_and_exits_can_trade_short(
    strategy: str, parameters: dict[str, Any], closes: list[int]
) -> None:
    snapshot = scenario([candle(close) for close in closes])
    params = CompositeParameters.model_validate(
        {
            "legs": [leg("signal", "short", 5, strategy, params=parameters)],
        }
    )
    settings = config(snapshot, params)
    raw = run(snapshot, settings)
    assert not raw.benchmark.same_base
    assert [(e.side, e.quantity) for d in raw.days for e in d.events] == [
        ("SELL", 5),
        ("BUY", 5),
    ]


@pytest.mark.parametrize(("rule", "fills"), [("through", []), ("touch", [98])])
def test_pullback_fill_rule_and_expiration(rule: str, fills: list[int]) -> None:
    snapshot = scenario([candle(100), candle(100, low=98)])
    params = CompositeParameters.model_validate(
        {
            "legs": [
                leg(
                    "dip",
                    "long",
                    5,
                    "t_trade",
                    params={
                        "trigger_mode": "pullback",
                        "entry_bps": 200,
                        "expire_bars": 1,
                        "fill_rule": rule,
                    },
                )
            ],
        }
    )
    settings = config(snapshot, params)
    raw = run(snapshot, settings)
    assert [event.price for event in raw.days[-1].events] == fills
    assert raw.days[-1].leg_events[0].reason_code == (
        "T_ENTRY_FILL" if fills else "T_ENTRY_EXPIRE"
    )


def test_five_minute_t_exit_at_close_restores_the_base() -> None:
    snapshot = scenario([candle(500), candle(502, opening=500), candle(501.50)], "5m")
    raw_params = DEFAULT_COMPOSITE.model_dump()
    raw_params["legs"][1]["strategy"]["params"]["eod_flatten"] = True
    raw_params["borrow_fee_apr"] = 36.5
    params = CompositeParameters.model_validate(raw_params)
    settings = config(snapshot, params)
    raw = run(snapshot, settings)
    day = raw.days[-1]
    assert [bar.position for bar in day.bars] == [-100, -70, -100]
    assert [bar.borrow_fees for bar in day.bars] == pytest.approx([0, 0, 50.15])
    assert day.events[-1].reason_code == "EOD_FLATTEN"

    daily = scenario([candle(500)])
    with pytest.raises(BacktestError, match="只支持 5 分钟线"):
        ReferenceEngine().run(daily, config(daily, params))


def test_rejected_overlay_does_not_create_virtual_inventory() -> None:
    snapshot = scenario([candle(100), candle(102, opening=100)])
    params = CompositeParameters.model_validate(
        {
            "legs": [
                leg("base", "short", 8, role="base"),
                leg("too_big", "short", 9, "t_trade"),
            ],
        }
    )
    settings = config(snapshot, params, capital=1000)
    raw = run(snapshot, settings)
    assert raw.days[-1].bars[-1].position == -8
    assert not raw.days[-1].events
    assert raw.days[-1].leg_events[0].reason_code == "INSUFFICIENT_MARGIN"
    assert summary(raw, settings).get("legs", [])[1]["fills"] == 0


def test_netting_recomputes_crosses_after_rejecting_an_unfunded_intent() -> None:
    snapshot = scenario([candle(100)])
    params = CompositeParameters.model_validate(
        {"legs": [leg("a", "short", 8), leg("b", "short", 12), leg("c", "long", 7)]}
    )
    settings = config(snapshot, params, capital=1000, fee=0, slip=0)
    raw = run(snapshot, settings)
    day = raw.days[0]
    assert [(event.side, event.quantity) for event in day.events] == [("SELL", 1)]
    assert [(event.leg_id, event.kind) for event in day.leg_events] == [
        ("b", "cancel"),
        ("a", "fill"),
        ("c", "fill"),
    ]
    assert [
        item["openPosition"]["quantity"]
        for item in summary(raw, settings).get("legs", [])
    ] == [
        -8,
        0,
        7,
    ]


def test_short_stop_takes_priority_when_both_t_exit_prices_are_touched() -> None:
    snapshot = scenario(
        [
            candle(100),
            candle(101, opening=100),
            candle(101, high=104, low=98),
        ]
    )
    params = CompositeParameters.model_validate(
        {
            "legs": [
                leg(
                    "short",
                    "short",
                    5,
                    "t_trade",
                    params={
                        "entry_bps": 100,
                        "target_bps": 100,
                        "stop_bps": 100,
                        "fill_rule": "touch",
                    },
                )
            ],
        }
    )
    settings = config(snapshot, params, fee=0, slip=0)
    raw = run(snapshot, settings)
    stop = raw.days[-1].events[0]
    assert stop.side == "BUY"
    assert stop.price == pytest.approx(102.01)
    assert stop.reason_code == "STOP_FIRST"
    assert raw.days[-1].bars[0].position == 0


def test_cash_pct_short_sizing_uses_initial_capital_and_margin_ratio() -> None:
    snapshot = scenario([candle(100), candle(95)])
    base = leg("base", "short", 1, role="base")
    base["allocation"] = {"type": "cash_pct", "value": 50}
    params = CompositeParameters.model_validate(
        {"legs": [base], "initial_margin_pct": 50}
    )
    settings = config(snapshot, params, capital=1000, fee=0, slip=0)
    raw = run(snapshot, settings)
    assert raw.benchmark.position == raw.days[0].bars[0].position == -10
    assert summary(raw, settings).get("legs", [])[0]["netPnl"] == 50


def test_native_quantity_limit_checks_negative_position_and_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter, "QUANTITY_MAX", 5)
    snapshot = scenario([candle(100), candle(99)])
    legs = [leg("a", "short", 3), leg("b", "short", 3)]
    for netting in (True, False):
        params = CompositeParameters.model_validate({"legs": legs, "netting": netting})
        settings = config(snapshot, params)
        assert ReferenceEngine().run(snapshot, settings).days[0].bars[0].position == -6
        with pytest.raises(EngineQuantityLimitError):
            NautilusEngine().run(snapshot, settings)


@pytest.mark.parametrize(
    "bad",
    [
        {"legs": []},
        {"legs": [leg("dup", "long", 1), leg("dup", "short", 1)]},
        {"legs": [{**leg("disabled", "long", 1), "enabled": False}]},
        {"legs": [leg("invalid-id", "long", 1)]},
        {"legs": [leg("nested", "short", 1, "composite")]},
        {"version": True},
        {"initial_margin_pct": 49},
        {"borrow_fee_apr": 51},
    ],
)
def test_invalid_composite_parameters_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CompositeParameters.model_validate({"legs": [leg("a", "long", 1)], **bad})
