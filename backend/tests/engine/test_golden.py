import json
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from backtest.engine.base import BacktestError, Engine
from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.results.builder import ResultContext, build_result, result_json
from backtest.results.metrics import Summary
from backtest.strategies.schemas import (
    BuyHold,
    IntradayParameters,
    IntradayT,
    RunConfig,
    SmaCross,
    SmaParameters,
    Strategy,
)

from .samples import FIXTURES, prototype_snapshot

EXTRACTOR = (
    Path(__file__).resolve().parents[3] / "scripts" / "extract-prototype-golden.mjs"
)
CONTEXT = ResultContext("golden", "0.1.0", datetime(2026, 4, 6, tzinfo=UTC))
G07_BUY_ATTEMPTS = {
    "2026-05-14": ("submit", "SIGNAL_ENTRY", 99.73, 1),
    "2026-05-15": ("cancel", "INSUFFICIENT_CASH", 99.849966, 1),
    "2026-09-21": ("submit", "SIGNAL_ENTRY", 120.37, 2),
    "2026-09-22": ("cancel", "INSUFFICIENT_CASH", 120.704136, 2),
}


def prototype_config(original: dict[str, Any]) -> RunConfig:
    params = original["params"]
    strategy: Strategy
    match original["strategyKind"]:
        case "hold":
            strategy = BuyHold()
        case "sma":
            strategy = SmaCross(
                params=SmaParameters(
                    fast=params["fast"],
                    slow=params["slow"],
                    allocation_pct=original["allocation"],
                    stop_loss_pct=original["stopLoss"],
                    take_profit_pct=original["takeProfit"],
                )
            )
        case "intraday":
            strategy = IntradayT(
                params=IntradayParameters(
                    base_shares=params["baseShares"],
                    order_shares=params["orderShares"],
                    max_shares=params["maxShares"],
                    entry_cents=params["entryCents"],
                    target_cents=params["targetCents"],
                    cost_cents=params["costCents"],
                    fill_rule=params["fillRule"],
                )
            )
        case unsupported:
            raise AssertionError(unsupported)
    return RunConfig(
        start=date.fromisoformat(original["start"]),
        end=date.fromisoformat(original["end"]),
        capital=original["capital"],
        fee_bps=original["feeBps"],
        slippage_bps=original["slipBps"],
        strategy=strategy,
    )


def compare_summary(actual: Summary, expected: dict[str, Any]) -> None:
    for key in ("closed", "wins", "maxPosition"):
        assert actual[key] == expected[key], key
    for key in ("ddA", "ddB"):
        assert actual[key] == pytest.approx(expected[key], abs=1e-6, rel=0), key
    for key in ("pctA", "pctB"):
        assert actual[key] == pytest.approx(expected[key], abs=1e-9, rel=0), key


@pytest.mark.parametrize("case", [f"G{number:02d}" for number in range(1, 17)])
@pytest.mark.parametrize(
    "engine", [ReferenceEngine(), NautilusEngine()], ids=["reference", "nautilus"]
)
def test_engine_matches_prototype(case: str, engine: Engine) -> None:
    expected = json.loads(
        (FIXTURES / f"expected/{case}.json").read_text(encoding="utf-8")
    )
    snapshot = prototype_snapshot(expected["config"]["dataKey"])
    config = prototype_config(expected["config"])
    if "error" in expected:
        with pytest.raises(BacktestError) as exc:
            engine.run(snapshot, config)
        assert exc.value.code == expected["error"]
        return

    raw = engine.run(snapshot, config)
    actual = build_result(raw, snapshot, config, engine, CONTEXT)
    compare_summary(actual["summary"], expected["summary"])
    assert actual["summary"]["netPnl"] == raw.days[-1].bars[-1].pnl_b
    for day, expected_day in zip(actual["days"], expected["days"], strict=True):
        assert day["date"] == expected_day["date"]
        for bar, values in zip(day["bars"], expected_day["bars"], strict=True):
            assert bar["position"] == values[0]
            assert bar["pnlA"] == pytest.approx(values[1], abs=1e-6, rel=0)
            assert bar["pnlB"] == pytest.approx(values[2], abs=1e-6, rel=0)
        actual_events = day["events"]
        if case == "G07" and day["date"] in G07_BUY_ATTEMPTS:
            # The prototype skipped these signals based on the closing price.
            kind, reason, price, order_id = G07_BUY_ATTEMPTS[day["date"]]
            attempted, *actual_events = actual_events
            assert (attempted["kind"], attempted["reasonCode"]) == (kind, reason)
            assert attempted["side"] == "BUY"
            assert attempted["quantity"] == attempted["barIndex"] == 0
            assert attempted["price"] == pytest.approx(price)
            assert attempted["orderId"] == order_id
        for event, expected_event in zip(
            actual_events, expected_day["events"], strict=True
        ):
            for key in ("kind", "side", "barIndex", "quantity"):
                assert event[key] == expected_event[key], key
            for key in ("price", "fee", "realizedPnl"):
                assert (key in event) == (key in expected_event), key
                if key in expected_event:
                    assert event.get(key) == pytest.approx(
                        expected_event[key], abs=1e-6, rel=0
                    ), key


@pytest.mark.parametrize("case", ["G01", "G08"])
@pytest.mark.parametrize(
    "engine", [ReferenceEngine(), NautilusEngine()], ids=["reference", "nautilus"]
)
def test_original_browser_parser_accepts_export(case: str, engine: Engine) -> None:
    expected = json.loads(
        (FIXTURES / f"expected/{case}.json").read_text(encoding="utf-8")
    )
    snapshot = prototype_snapshot(expected["config"]["dataKey"])
    config = prototype_config(expected["config"])
    first = result_json(
        build_result(engine.run(snapshot, config), snapshot, config, engine, CONTEXT)
    )
    second = result_json(
        build_result(engine.run(snapshot, config), snapshot, config, engine, CONTEXT)
    )
    assert first == second
    subprocess.run(
        ["node", str(EXTRACTOR), "--parse"],
        input=first,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )
