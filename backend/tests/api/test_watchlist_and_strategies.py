from contextlib import closing
from pathlib import Path

import pytest

from backtest.api.main import create_app
from backtest.config import Settings
from tests.api.oidc_provider import OidcProvider
from tests.api.test_platform import (
    HEADERS,
    RecordingQuote,
    _free_port,
    _login,
    _serve,
    _tls,
    _use,
)


@pytest.fixture
def api_stack(tmp_path: Path):
    oidc = OidcProvider()
    issuer = oidc.start()
    port = _free_port()
    cert, key = _tls(tmp_path)
    base = f"https://127.0.0.1:{port}"
    _use(base)
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path / "data",
        public_url=base,
        session_secret="w" * 32,
        oidc_issuer=issuer,
        oidc_client_id="backtest",
        oidc_client_secret="backtest-secret",
        oidc_admin_groups="backtest-admin",
    )
    app = create_app(settings, quote_client=RecordingQuote())
    server, _ = _serve(app, port=port, cert=cert, key=key)
    try:
        yield {"base": base, "provider": oidc, "db_url": settings.sqlite_url()}
    finally:
        server.should_exit = True
        oidc.stop()


def test_symbol_search_and_watchlist_import_isolation(
    api_stack: dict[str, object],
) -> None:
    with closing(_login(api_stack, sub="alice")) as alice:
        # Search by English ticker, Chinese alias, and custom bare ticker
        res = alice.get("/api/symbols", params={"q": "英伟达"})
        assert res.status_code == 200
        codes = [item["code"] for item in res.json()["items"]]
        assert "US.NVDA" in codes

        custom = alice.get("/api/symbols", params={"q": "crwd"})
        assert custom.status_code == 200
        assert custom.json()["items"][0]["code"] == "US.CRWD"

        # Batch import with bare tickers, duplicates, and invalid entries
        imported = alice.post(
            "/api/watchlist",
            headers=HEADERS,
            json={"symbols": ["nvda", "US.SPY", "spy", "bad code!"]},
        )
        assert imported.status_code == 201
        body = imported.json()
        assert body["imported"] == ["US.NVDA", "US.SPY"]
        assert body["invalid"] == ["bad code!"]
        assert {item["code"] for item in body["items"]} == {"US.NVDA", "US.SPY"}

        # Duplicate import skips existing
        again = alice.post(
            "/api/watchlist",
            headers=HEADERS,
            json={"symbols": ["US.SPY", "QQQ"]},
        )
        assert again.status_code == 201
        assert again.json()["imported"] == ["US.QQQ"]
        assert again.json()["skipped"] == ["US.SPY"]

        # Search marks imported items
        found = alice.get("/api/symbols", params={"q": "SPY"}).json()["items"]
        spy = next(item for item in found if item["code"] == "US.SPY")
        assert spy["imported"] is True

        # Delete from watchlist
        deleted = alice.delete("/api/watchlist/nvda", headers=HEADERS)
        assert deleted.status_code == 200
        remaining = {
            item["code"] for item in alice.get("/api/watchlist").json()["items"]
        }
        assert remaining == {"US.SPY", "US.QQQ"}

    with closing(_login(api_stack, sub="bob")) as bob:
        assert bob.get("/api/watchlist").json()["items"] == []
        assert bob.delete("/api/watchlist/US.SPY", headers=HEADERS).status_code == 404


def test_saved_strategies_crud_validation_and_isolation(
    api_stack: dict[str, object],
) -> None:
    with closing(_login(api_stack, sub="alice")) as alice:
        # Reject invalid SMA params (fast >= slow)
        bad = alice.post(
            "/api/saved-strategies",
            headers=HEADERS,
            json={
                "name": "坏均线",
                "period": "1d",
                "capital": 25000,
                "fee_bps": 1,
                "slippage_bps": 2,
                "strategy": {
                    "id": "sma_cross",
                    "params": {"fast": 30, "slow": 10},
                },
            },
        )
        assert bad.status_code == 422

        # Reject intraday_t on 1d
        bad_period = alice.post(
            "/api/saved-strategies",
            headers=HEADERS,
            json={
                "name": "日线做T",
                "period": "1d",
                "capital": 25000,
                "strategy": {"id": "intraday_t", "params": {}},
            },
        )
        assert bad_period.status_code == 422

        # Create valid saved strategy
        created = alice.post(
            "/api/saved-strategies",
            headers=HEADERS,
            json={
                "name": "快慢均线 8/21",
                "description": "带 5% 止损",
                "period": "1d",
                "capital": 50000,
                "fee_bps": 1.5,
                "slippage_bps": 2,
                "strategy": {
                    "id": "sma_cross",
                    "params": {
                        "fast": 8,
                        "slow": 21,
                        "allocation_pct": 80,
                        "stop_loss_pct": 5,
                        "take_profit_pct": 15,
                    },
                },
            },
        )
        assert created.status_code == 201
        preset = created.json()
        preset_id = preset["id"]
        assert preset["name"] == "快慢均线 8/21"
        assert preset["params"]["fast"] == 8

        listed = alice.get("/api/saved-strategies").json()["items"]
        assert len(listed) == 1
        assert listed[0]["id"] == preset_id

        # Update preset
        updated = alice.put(
            f"/api/saved-strategies/{preset_id}",
            headers=HEADERS,
            json={
                "name": "快慢均线 5/20",
                "description": "更敏感",
                "period": "5m",
                "capital": 30000,
                "fee_bps": 1,
                "slippage_bps": 2,
                "strategy": {
                    "id": "sma_cross",
                    "params": {
                        "fast": 5,
                        "slow": 20,
                        "allocation_pct": 100,
                        "stop_loss_pct": 3,
                        "take_profit_pct": 10,
                    },
                },
            },
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "快慢均线 5/20"
        assert updated.json()["period"] == "5m"

    with closing(_login(api_stack, sub="bob")) as bob:
        assert bob.get("/api/saved-strategies").json()["items"] == []
        assert (
            bob.delete(
                f"/api/saved-strategies/{preset_id}", headers=HEADERS
            ).status_code
            == 404
        )

    with closing(_login(api_stack, sub="alice")) as alice:
        deleted = alice.delete(f"/api/saved-strategies/{preset_id}", headers=HEADERS)
        assert deleted.status_code == 200
        assert alice.get("/api/saved-strategies").json()["items"] == []


def test_rule_catalog_and_saved_json_round_trip(api_stack: dict[str, object]) -> None:
    with closing(_login(api_stack, sub="alice")) as client:
        catalog = client.get("/api/strategies")
        assert catalog.status_code == 200
        definitions = {item["id"]: item for item in catalog.json()}
        for strategy_id in (
            "rsi_reversion",
            "bollinger",
            "breakout",
            "dca",
            "rule_builder",
        ):
            assert definitions[strategy_id]["periods"] == ["1d", "5m"]
        rule = definitions["rule_builder"]
        assert rule["params_schema"]["properties"]["version"]["const"] == 1
        document = rule["default_params"]
        preset = {
            "name": "规则预设",
            "period": "1d",
            "strategy": {"id": "rule_builder", "params": document},
        }
        response = client.post("/api/saved-strategies", headers=HEADERS, json=preset)
        assert response.status_code == 201
        assert response.json()["params"] == document
        document["entry"]["conditions"][0]["left"] = {"indicator": "missing"}
        response = client.post("/api/saved-strategies", headers=HEADERS, json=preset)
        assert response.status_code == 422
        stored = client.get("/api/saved-strategies").json()["items"]
        assert len(stored) == 1
        assert stored[0]["params"]["entry"]["conditions"][0]["left"] == {
            "indicator": "fast"
        }
