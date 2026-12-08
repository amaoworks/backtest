import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.pool import NullPool

from backtest.clock import utcnow
from backtest.db.models import AuditLog, SavedStrategy, SharedStrategy, User
from backtest.db.session import make_session_factory, session_scope, sqlite_url
from tests.api.test_platform import HEADERS, _login
from tests.api.test_watchlist_and_strategies import api_stack as api_stack

SAVED = "/api/saved-strategies"
PLAZA = "/api/strategy-plaza"
DIRECT_SHARE = {
    "name": "日线均线",
    "period": "1d",
    "strategy": {"id": "sma_cross", "params": {"fast": 8, "slow": 21}},
}


def test_share_import_and_unshare_snapshot(api_stack: dict[str, object]) -> None:
    sessions = make_session_factory(str(api_stack["db_url"]))
    with (
        closing(_login(api_stack, sub="alice")) as alice,
        closing(_login(api_stack, sub="bob")) as bob,
        closing(_login(api_stack, sub="moderator", groups=["backtest-admin"])) as admin,
    ):
        rule = next(
            item["default_params"]
            for item in alice.get("/api/strategies").json()
            if item["id"] == "rule_builder"
        )
        body = {
            "name": "趋势规则",
            "description": "收盘价与均线交叉",
            "period": "1d",
            "capital": 32000,
            "fee_bps": 1.5,
            "slippage_bps": 3,
            "strategy": {"id": "rule_builder", "params": rule},
        }
        response = alice.post(SAVED, headers=HEADERS, json=body)
        assert response.status_code == 201
        preset = response.json()
        preset_id = preset["id"]
        assert preset["shared_id"] is None
        assert preset["imported_from_id"] is None
        assert alice.get(SAVED).json()["items"] == [preset]

        for request in ({}, DIRECT_SHARE):
            rejected = bob.post(
                PLAZA, headers=HEADERS, json={**request, "source_preset_id": preset_id}
            )
            assert rejected.status_code == 404
            assert rejected.json()["error"] == {
                "code": "NOT_FOUND",
                "message": "找不到该已保存策略。",
            }
        response = alice.post(
            PLAZA, headers=HEADERS, json={"source_preset_id": preset_id}
        )
        assert response.status_code == 201
        original = response.json()
        share_id = original["id"]
        share_url = f"{PLAZA}/{share_id}"
        import_url = f"{share_url}/import"
        assert original["source_preset_id"] == preset_id
        assert original["is_mine"] and original["can_delete"]
        assert original["params"] == rule
        assert alice.get(SAVED).json()["items"] == [{**preset, "shared_id": share_id}]
        bob_item = bob.get(PLAZA).json()["items"][0]
        assert bob_item == {
            **original,
            "source_preset_id": None,
            "is_mine": False,
            "can_delete": False,
        }
        assert {"email", "sub", "issuer", "author_id", "username"}.isdisjoint(bob_item)
        assert bob_item["author_name"] == "alice"
        assert preset_id not in json.dumps(bob_item)

        with ThreadPoolExecutor(max_workers=2) as pool:
            imports = [
                pool.submit(bob.post, import_url, headers=HEADERS) for _ in range(2)
            ]
        results = [pending.result() for pending in imports]
        assert [result.status_code for result in results] == [201, 201]
        first, retry = sorted(
            (result.json() for result in results),
            key=lambda item: item["already_imported"],
        )
        assert not first["already_imported"] and retry["already_imported"]
        imported = first["preset"]
        assert retry["preset"] == imported
        assert (
            retry["item"]
            == first["item"]
            == {**bob_item, "imports_count": 1, "imported_preset_id": imported["id"]}
        )
        assert imported["imported_from_id"] == share_id
        assert imported["shared_id"] is None
        assert imported["params"] == rule
        assert bob.get(SAVED).json()["items"] == [imported]
        assert bob.get(PLAZA).json()["items"] == [first["item"]]
        assert alice.get(PLAZA).json()["items"][0]["imported_preset_id"] is None

        response = alice.post(
            PLAZA,
            headers=HEADERS,
            json={
                "source_preset_id": preset_id,
                "name": "趋势规则更新",
                "description": "五分钟版",
                "period": "5m",
                "capital": 45000,
                "fee_bps": 0,
                "slippage_bps": 0,
            },
        )
        assert response.status_code == 201
        updated_share = response.json()
        assert updated_share == {
            **original,
            "name": "趋势规则更新",
            "description": "五分钟版",
            "period": "5m",
            "capital": 45000,
            "fee_bps": 0,
            "slippage_bps": 0,
            "imports_count": 1,
            "updated_at": updated_share["updated_at"],
        }
        assert updated_share["updated_at"] > original["updated_at"]
        assert alice.get(PLAZA).json() == {"items": [updated_share], "total": 1}

        response = alice.put(f"{SAVED}/{preset_id}", headers=HEADERS, json=DIRECT_SHARE)
        assert response.status_code == 200
        assert response.json()["shared_id"] == share_id
        assert bob.get(SAVED).json()["items"] == [imported]
        assert alice.get(PLAZA).json()["items"] == [updated_share]
        assert alice.delete(f"{SAVED}/{preset_id}", headers=HEADERS).status_code == 200
        assert alice.get(PLAZA).json()["items"] == [
            {**updated_share, "source_preset_id": None}
        ]
        assert bob.get(SAVED).json()["items"] == [imported]

        assert (
            bob.delete(f"{SAVED}/{imported['id']}", headers=HEADERS).status_code == 200
        )
        assert bob.get(PLAZA).json()["items"][0]["imported_preset_id"] is None
        response = bob.post(import_url, headers=HEADERS)
        assert response.status_code == 201
        reimported = response.json()
        assert reimported["already_imported"] is False
        assert reimported["preset"]["id"] != imported["id"]
        assert reimported["preset"]["name"] == updated_share["name"]
        assert reimported["item"]["imports_count"] == 2

        denied = bob.delete(share_url, headers=HEADERS)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "NOT_ALLOWED"
        admin_item = admin.get(PLAZA).json()["items"][0]
        assert admin_item["can_delete"] and not admin_item["is_mine"]
        assert admin_item["source_preset_id"] is None
        deleted = admin.delete(share_url, headers=HEADERS)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True}
        assert bob.get(PLAZA).json() == {"items": [], "total": 0}
        assert bob.get(SAVED).json()["items"] == [reimported["preset"]]
        assert bob.post(import_url, headers=HEADERS).status_code == 404
        assert admin.delete(share_url, headers=HEADERS).status_code == 404

        with session_scope(sessions) as session:
            audits = session.scalars(
                select(AuditLog)
                .where(AuditLog.target == share_id)
                .order_by(AuditLog.id)
            ).all()
            assert [row.action for row in audits] == [
                "plaza_share",
                "plaza_import",
                "plaza_update",
                "plaza_import",
                "plaza_unshare",
            ]
            assert json.loads(audits[1].detail_json or "{}") == {
                "preset_id": imported["id"],
                "strategy_id": "rule_builder",
            }


def test_direct_sharing_search_filters_and_order(api_stack: dict[str, object]) -> None:
    sessions = make_session_factory(str(api_stack["db_url"]))
    with (
        closing(_login(api_stack, sub="alice")) as alice,
        closing(_login(api_stack, sub="bob")) as bob,
    ):
        with session_scope(sessions) as session:
            author = session.get(User, alice.get("/api/me").json()["id"])
            assert author is not None
            author.display_name = "Élodie"
        response = alice.post(
            PLAZA,
            headers=HEADERS,
            json={
                **DIRECT_SHARE,
                "name": "Élan 100%",
                "description": "趋势信号 Momentum",
            },
        )
        assert response.status_code == 201
        first = response.json()
        assert first["source_preset_id"] is None
        assert (first["capital"], first["fee_bps"], first["slippage_bps"]) == (
            25000,
            1,
            2,
        )
        response = bob.post(f"{PLAZA}/{first['id']}/import", headers=HEADERS)
        assert response.status_code == 201
        response = bob.post(
            PLAZA,
            headers=HEADERS,
            json={
                "name": "日内方案",
                "period": "5m",
                "strategy": {"id": "intraday_t", "params": {}},
            },
        )
        assert response.status_code == 201
        second = response.json()

        for params in (
            {"q": "éLAN"},
            {"q": "100%"},
            {"q": "mOMenTUM"},
            {"q": "ÉLODIE"},
            {"q": "ALICE"},
            {"strategy_id": "sma_cross", "period": "1d"},
        ):
            payload = bob.get(PLAZA, params=params).json()
            assert payload["total"] == 1
            assert [item["id"] for item in payload["items"]] == [first["id"]]
            assert payload["items"][0]["author_name"] == "Élodie"
        for params in (
            {"q": "_"},
            {"q": "alice@example.test"},
            {"strategy_id": "sma_cross", "period": "5m"},
        ):
            assert bob.get(PLAZA, params=params).json() == {"items": [], "total": 0}
        mine = bob.get(PLAZA, params={"scope": "mine"}).json()
        assert mine == {"items": [second], "total": 1}
        for sort, expected in (
            ("recent", [second, first]),
            ("popular", [first, second]),
        ):
            payload = bob.get(PLAZA, params={"scope": "all", "sort": sort}).json()
            assert payload["total"] == 2
            assert [item["id"] for item in payload["items"]] == [
                item["id"] for item in expected
            ]
        limited = bob.get(PLAZA, params={"limit": -5}).json()
        assert limited == {"items": [second], "total": 2}
        assert bob.delete(f"{PLAZA}/{second['id']}", headers=HEADERS).status_code == 200


def test_plaza_validation_and_authentication(api_stack: dict[str, object]) -> None:
    with httpx.Client(base_url=str(api_stack["base"]), verify=False) as anonymous:
        assert anonymous.get(PLAZA).status_code == 401
        assert (
            anonymous.post(PLAZA, headers=HEADERS, json=DIRECT_SHARE).status_code == 401
        )
        assert (
            anonymous.post(f"{PLAZA}/missing/import", headers=HEADERS).status_code
            == 401
        )
        assert anonymous.delete(f"{PLAZA}/missing", headers=HEADERS).status_code == 401

    with closing(_login(api_stack, sub="alice")) as alice:
        for body, field, message in (
            ({}, "strategy", "请提供要分享的策略方案。"),
            ({**DIRECT_SHARE, "name": None}, "name", "请输入策略名称。"),
            ({**DIRECT_SHARE, "period": None}, "period", "请选择K线周期。"),
            ({**DIRECT_SHARE, "period": "30m"}, "period", "请求格式错误。"),
            ({**DIRECT_SHARE, "capital": 25000.001}, "capital", "策略参数无效。"),
            ({**DIRECT_SHARE, "unexpected": True}, "unexpected", "请求格式错误。"),
        ):
            response = alice.post(PLAZA, headers=HEADERS, json=body)
            assert response.status_code == 422
            assert response.json()["error"] == {
                "code": "VALIDATION_ERROR",
                "message": message,
                "details": {"field": field},
            }
        for strategy, field in (
            (
                {"id": "sma_cross", "params": {"fast": 30, "slow": 10}},
                "strategy.sma_cross.params",
            ),
            ({"id": "intraday_t", "params": {}}, "period"),
        ):
            response = alice.post(
                PLAZA, headers=HEADERS, json={**DIRECT_SHARE, "strategy": strategy}
            )
            assert response.status_code == 422
            assert response.json()["error"]["details"]["field"] == field
        assert alice.get(PLAZA).json() == {"items": [], "total": 0}


@pytest.mark.parametrize("params_json", ["{", '{"fast":30,"slow":10}'])
def test_invalid_stored_strategy_cannot_be_imported(
    api_stack: dict[str, object], params_json: str
) -> None:
    sessions = make_session_factory(str(api_stack["db_url"]))
    with (
        closing(_login(api_stack, sub="alice")) as alice,
        closing(_login(api_stack, sub="bob")) as bob,
    ):
        response = alice.post(PLAZA, headers=HEADERS, json=DIRECT_SHARE)
        assert response.status_code == 201
        share_id = response.json()["id"]
        with session_scope(sessions) as session:
            share = session.get(SharedStrategy, share_id)
            assert share is not None
            share.params_json = params_json
        response = bob.post(f"{PLAZA}/{share_id}/import", headers=HEADERS)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert bob.get(SAVED).json() == {"items": []}
        with session_scope(sessions) as session:
            share = session.get(SharedStrategy, share_id)
            assert share is not None
            assert share.imports_count == 0


def test_plaza_quotas_and_existing_import_at_limit(
    api_stack: dict[str, object],
) -> None:
    sessions = make_session_factory(str(api_stack["db_url"]))
    with (
        closing(_login(api_stack, sub="alice")) as alice,
        closing(_login(api_stack, sub="bob")) as bob,
    ):
        response = alice.post(SAVED, headers=HEADERS, json=DIRECT_SHARE)
        assert response.status_code == 201
        preset_id = response.json()["id"]
        response = alice.post(
            PLAZA, headers=HEADERS, json={"source_preset_id": preset_id}
        )
        assert response.status_code == 201
        share_id = response.json()["id"]
        import_url = f"{PLAZA}/{share_id}/import"
        first_import = bob.post(import_url, headers=HEADERS)
        assert first_import.status_code == 201

        alice_id = alice.get("/api/me").json()["id"]
        bob_id = bob.get("/api/me").json()["id"]
        with session_scope(sessions) as session:
            preset = session.get(SavedStrategy, preset_id)
            assert preset is not None
            now = utcnow()
            fields = {
                "name": preset.name,
                "strategy_id": preset.strategy_id,
                "params_json": preset.params_json,
                "period": preset.period,
                "capital": preset.capital,
                "fee_bps": preset.fee_bps,
                "slippage_bps": preset.slippage_bps,
                "created_at": now,
                "updated_at": now,
            }
            session.add_all(
                [
                    SharedStrategy(
                        id=f"seed-share-{index:03}", author_id=alice_id, **fields
                    )
                    for index in range(99)
                ]
            )
            session.add_all(
                [
                    SavedStrategy(
                        id=f"seed-preset-{index:03}", owner_id=bob_id, **fields
                    )
                    for index in range(99)
                ]
            )

        rejected = alice.post(PLAZA, headers=HEADERS, json=DIRECT_SHARE)
        assert rejected.status_code == 429
        assert rejected.json()["error"] == {
            "code": "QUEUE_FULL",
            "message": "分享的策略数量已达上限（100 个）。",
        }
        updated = alice.post(
            PLAZA, headers=HEADERS, json={**DIRECT_SHARE, "source_preset_id": preset_id}
        )
        assert updated.status_code == 201
        assert updated.json()["id"] == share_id
        assert updated.json()["imports_count"] == 1
        retry = bob.post(import_url, headers=HEADERS)
        assert retry.status_code == 201
        assert retry.json()["already_imported"] is True
        assert retry.json()["item"]["imports_count"] == 1
        rejected = bob.post(f"{PLAZA}/seed-share-000/import", headers=HEADERS)
        assert rejected.status_code == 429
        assert rejected.json()["error"] == {
            "code": "QUEUE_FULL",
            "message": "保存的策略数量已达上限（100 个）。",
        }

        assert bob.post(PLAZA, headers=HEADERS, json=DIRECT_SHARE).status_code == 201
        payload = bob.get(PLAZA, params={"limit": 999}).json()
        assert payload["total"] == 101
        assert len(payload["items"]) == 100
        assert payload["items"][2]["id"] == "seed-share-098"


def test_strategy_plaza_sqlite_migration_round_trip(tmp_path: Path) -> None:
    url = sqlite_url(tmp_path)
    config = Config()
    config.set_main_option("script_location", "backtest.db:migrations")
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url, poolclass=NullPool)
    command.upgrade(config, "head")
    command.downgrade(config, "0006_cache_namespace")
    assert not inspect(engine).has_table("shared_strategies")
    assert "imported_from_id" not in {
        column["name"] for column in inspect(engine).get_columns("saved_strategies")
    }
    with engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO users (id, issuer, sub, role, created_at)
                VALUES ('alice', 'local', 'alice', 'user', CURRENT_TIMESTAMP)
            """)
        )
        connection.execute(
            text("""
            INSERT INTO saved_strategies
                (id, owner_id, name, strategy_id, params_json, period, capital, fee_bps, slippage_bps, created_at, updated_at)
            VALUES ('legacy', 'alice', '旧策略', 'sma_cross', '{}', '1d', 25000, 1, 2, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """)
        )
    command.upgrade(config, "head")
    inspector = inspect(engine)
    assert {index["name"] for index in inspector.get_indexes("shared_strategies")} == {
        "shared_strategies_updated",
        "shared_strategies_imports",
        "shared_strategies_author",
    }
    with engine.connect() as connection:
        assert connection.execute(
            text(
                "SELECT name, imported_from_id FROM saved_strategies WHERE id = 'legacy'"
            )
        ).one() == ("旧策略", None)
    command.downgrade(config, "0006_cache_namespace")
    with engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT name FROM saved_strategies WHERE id = 'legacy'")
            )
            == "旧策略"
        )
    engine.dispose()
