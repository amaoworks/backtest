from dataclasses import replace
from datetime import UTC, datetime
from math import fsum

import pytest

from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.engine.service import run_backtest
from backtest.results.builder import ResultContext
from backtest.strategies.schemas import (
    BuyHold,
    IntradayParameters,
    IntradayT,
    RunConfig,
)

from .samples import candle, prototype_snapshot, scenario

CONTEXT = ResultContext("calculation-test", "0.1.0", datetime(2026, 4, 6, tzinfo=UTC))


@pytest.mark.parametrize(
    ("capital", "opening", "closing", "fee"),
    [
        (100.0, 100.000000005, 100.000000005, 0.0),
        (1_000_000_000.0, 0.0123456789, 0.01235, 1.0),
    ],
)
def test_native_tracks_cash_at_whole_share_boundaries(
    capital: float, opening: float, closing: float, fee: float
) -> None:
    snapshot = scenario([candle(closing, opening=opening)])
    day = snapshot.bars[0].trading_date
    config = RunConfig(
        start=day,
        end=day,
        capital=capital,
        fee_bps=fee,
        slippage_bps=0,
        strategy=BuyHold(),
    )
    reference = ReferenceEngine().run(snapshot, config).days[0].bars[0]
    native = NautilusEngine().run(snapshot, config).days[0].bars[0]
    assert reference.position == native.position > 0
    assert native.pnl_b == pytest.approx(reference.pnl_b, abs=1e-6, rel=0)


@pytest.mark.parametrize("engine_env", [None, "reference"])
def test_configured_engine_produces_export_and_reconcilable_summary(
    monkeypatch: pytest.MonkeyPatch, engine_env: str | None
) -> None:
    if engine_env is None:
        monkeypatch.delenv("ENGINE", raising=False)
    else:
        monkeypatch.setenv("ENGINE", engine_env)
    snapshot = replace(
        prototype_snapshot("intraday"), source="upload", upload_id="upload-1"
    )
    config = RunConfig(
        start=snapshot.bars[0].trading_date,
        end=snapshot.bars[-1].trading_date,
        capital=25000,
        strategy=IntradayT(params=IntradayParameters(cost_cents=1)),
    )
    result = run_backtest(snapshot, config, CONTEXT)
    assert result["meta"]["engine"]["name"] == (engine_env or "nautilus")
    assert result["config"]["data"] == {"source": "upload", "upload_id": "upload-1"}

    bars = [bar for day in result["days"] for bar in day["bars"]]
    fills = [
        event
        for day in result["days"]
        for event in day["events"]
        if event["kind"] == "fill"
    ]
    realized = [event["realizedPnl"] for event in fills if "realizedPnl" in event]
    summary = result["summary"]
    assert summary["totalFees"] == pytest.approx(
        fsum(event.get("fee", 0) for event in fills)
    )
    assert summary["netReturn"] == bars[-1]["pnlB"] / config.capital
    assert summary["maxPosition"] == max(bar["position"] for bar in bars)
    assert summary["closed"] == len(realized)
    assert summary["winRate"] == sum(value > 1e-8 for value in realized) / len(realized)
    assert summary["openPosition"]["quantity"] == bars[-1]["position"]
    assert summary["openPosition"]["unrealizedPnl"] == pytest.approx(
        bars[-1]["pnlB"] - fsum(realized)
    )
