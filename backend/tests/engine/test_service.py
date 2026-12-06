from dataclasses import replace
from datetime import UTC, datetime
from math import fsum
from pathlib import Path

import pytest
from nautilus_trader.model.objects import QUANTITY_MAX

from backtest.engine.nautilus import NautilusEngine
from backtest.engine.reference import ReferenceEngine
from backtest.engine.service import run_backtest, run_with_overview
from backtest.results.builder import ResultContext
from backtest.results.export import (
    csv_cell,
    read_json,
    trades_csv,
    write_error,
    write_result_tree,
)
from backtest.strategies.dca import Dca, DcaParameters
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


@pytest.mark.parametrize("accumulate", [False, True])
def test_default_engine_completes_orders_beyond_native_quantity_limit(
    monkeypatch: pytest.MonkeyPatch, accumulate: bool
) -> None:
    monkeypatch.delenv("ENGINE", raising=False)
    snapshot = scenario([candle(0.000001)] * 3)
    config = RunConfig(
        start=snapshot.bars[0].trading_date,
        end=snapshot.bars[-1].trading_date,
        capital=1_000_000_000,
        fee_bps=0,
        slippage_bps=0,
        strategy=(
            Dca(params=DcaParameters(interval_bars=1, amount=20_000_000))
            if accumulate
            else BuyHold()
        ),
    )
    result, overview = run_with_overview(snapshot, config, CONTEXT)
    assert result["meta"]["engine"]["name"] == "reference"
    assert any(
        "NautilusTrader 上限" in warning for warning in result["meta"]["warnings"]
    )
    assert result["summary"]["maxPosition"] > QUANTITY_MAX
    if accumulate:
        assert (
            max(event["quantity"] for day in result["days"] for event in day["events"])
            <= QUANTITY_MAX
        )
    monkeypatch.setenv("ENGINE", "reference")
    reference, reference_overview = run_with_overview(snapshot, config, CONTEXT)
    assert result["days"] == reference["days"]
    assert result["summary"] == reference["summary"]
    assert overview == reference_overview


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


def test_export_writes_tree_and_escapes_csv_formulas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENGINE", "reference")
    snapshot = prototype_snapshot("daily")
    config = RunConfig(
        start=snapshot.bars[0].trading_date,
        end=snapshot.bars[5].trading_date,
        capital=25000,
        strategy=BuyHold(),
    )
    result, overview = run_with_overview(snapshot, config, CONTEXT)
    assert csv_cell("=SUM(A1)") == "'=SUM(A1)"
    assert csv_cell("+1") == "'+1"
    assert csv_cell("-1") == "'-1"
    assert csv_cell("@cmd") == "'@cmd"
    assert csv_cell(None) == ""
    assert csv_cell("plain") == "plain"

    csv_bytes = trades_csv(result)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    text = csv_bytes.decode("utf-8-sig")
    assert (
        '"date","time","side","price","quantity","order_id","fee","realized_pnl","reason","reason_code"\r\n'
        in text
    )
    assert '"HOLD_ENTRY"' in text

    out_dir = tmp_path / "daily-result"
    write_result_tree(out_dir, result, overview)
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "overview.json").exists()
    assert (out_dir / "days" / "all.json").exists()
    assert (out_dir / "result.json.gz").exists()
    assert read_json(out_dir / "summary.json") != {}

    err_dir = tmp_path / "err-result"
    write_error(err_dir, "ENGINE_ERROR", "boom")
    assert read_json(err_dir / "error.json") == {
        "code": "ENGINE_ERROR",
        "message": "boom",
    }
