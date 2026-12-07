import threading
import time
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from backtest.api.main import create_app
from backtest.config import Settings
from backtest.data.futu_client import HttpResult
from backtest.data.futu_config import ManagedFutuClient
from backtest.db.models import AuditLog, FutuSetting
from backtest.db.session import session_scope
from backtest.jobs.worker import serve
from tests.api.oidc_provider import OidcProvider
from tests.api.test_platform import HEADERS, _free_port, _login, _serve, _tls, _use


def _ed25519_pem() -> str:
    return (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def _rsa_pem() -> str:
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def test_ypass_groups_admin_and_web_futu_config_hot_reload(tmp_path: Path) -> None:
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
        session_secret="a" * 32,
        oidc_issuer=issuer,
        oidc_client_id="backtest",
        oidc_client_secret="backtest-secret",
        oidc_admin_groups="backtest-admin, ops-admin",
    )

    quota_calls: list[dict[str, str]] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, body
        quota_calls.append(dict(headers))
        return HttpResult(
            200, {}, {"ret_code": 0, "data": {"used": 4, "remaining": 96}}
        )

    app = create_app(settings)
    managed = ManagedFutuClient(
        app.state.sessions,
        settings,
        sender=sender,
        sync_clock=False,
    )
    app.state.quote_client = managed
    app.state.futu_test_sender = sender
    server, _ = _serve(app, port=port, cert=cert, key=key)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, managed, stop), daemon=True)
    worker.start()

    stack = {"base": base, "provider": oidc}
    try:
        # Regular user (not in OIDC_ADMIN_GROUPS) cannot access admin endpoints
        with closing(_login(stack, sub="bob", groups=["backtest"])) as bob:
            assert bob.get("/api/me").json()["role"] == "user"
            assert bob.get("/api/admin/futu").status_code == 403
            assert (
                bob.put(
                    "/api/admin/futu/config",
                    headers=HEADERS,
                    json={"api_base": "https://webapi.futunn.com"},
                ).status_code
                == 403
            )
            assert (
                bob.post("/api/admin/futu/test", headers=HEADERS, json={}).status_code
                == 403
            )
            assert (
                bob.delete("/api/admin/futu/config", headers=HEADERS).status_code == 403
            )

        # Admin user matched via YPASS groups
        with closing(
            _login(stack, sub="alice", groups=["backtest", "backtest-admin"])
        ) as alice:
            assert alice.get("/api/me").json()["role"] == "admin"

            # Wait briefly for initial unconfigured worker probe
            for _ in range(30):
                health = alice.get("/api/health").json()
                if health["futu"]["detail"] == "未配置富途 WebAPI 的 AppKey 或私钥。":
                    break
                time.sleep(0.1)
            assert alice.get("/api/health").json()["futu"]["status"] == "down"

            initial = alice.get("/api/admin/futu")
            assert initial.status_code == 200
            body = initial.json()
            assert body["connected"] is False
            assert body["config"]["source"] == "env"
            assert body["config"]["has_private_key"] is False
            assert body["config"]["can_save_private_key"] is True

            # Reject bad PEM and mismatched algorithm
            bad_pem = alice.put(
                "/api/admin/futu/config",
                headers=HEADERS,
                json={
                    "api_base": "https://webapi.futunn.com",
                    "api_key": "my-app-key-1234",
                    "private_key_pem": "not-a-valid-pem",
                    "sign_alg": "Ed25519",
                    "rate_limit_per_30s": 35,
                    "time_key_semantics": "bar_end",
                },
            )
            assert bad_pem.status_code == 422

            rsa_pem = _rsa_pem()
            wrong_alg = alice.put(
                "/api/admin/futu/config",
                headers=HEADERS,
                json={
                    "api_base": "https://webapi.futunn.com",
                    "api_key": "my-app-key-1234",
                    "private_key_pem": rsa_pem,
                    "sign_alg": "Ed25519",
                    "rate_limit_per_30s": 35,
                    "time_key_semantics": "bar_end",
                },
            )
            assert wrong_alg.status_code == 422

            # Test unsaved draft config via POST /api/admin/futu/test
            ed_pem = _ed25519_pem()
            draft_test = alice.post(
                "/api/admin/futu/test",
                headers=HEADERS,
                json={
                    "api_base": "https://webapi.futunn.com",
                    "api_key": "draft-key-9999",
                    "private_key_pem": ed_pem,
                    "sign_alg": "Ed25519",
                    "rate_limit_per_30s": 30,
                },
            )
            assert draft_test.status_code == 200
            assert draft_test.json()["ok"] is True
            assert draft_test.json()["used_quota"] == 4
            assert draft_test.json()["remaining_quota"] == 96

            # Save valid config via PUT /api/admin/futu/config
            saved = alice.put(
                "/api/admin/futu/config",
                headers=HEADERS,
                json={
                    "api_base": "https://webapi.futunn.com",
                    "api_key": "my-app-key-1234",
                    "private_key_pem": ed_pem,
                    "sign_alg": "Ed25519",
                    "rate_limit_per_30s": 35,
                    "time_key_semantics": "bar_end",
                },
            )
            assert saved.status_code == 200, saved.text
            saved_cfg = saved.json()["config"]
            assert saved_cfg["source"] == "database"
            assert saved_cfg["api_key_masked"] == "my-a…1234"
            assert saved_cfg["has_private_key"] is True
            assert saved_cfg["private_key_source"] == "database"
            assert saved_cfg["time_key_semantics"] == "bar_end"
            assert "BEGIN PRIVATE KEY" not in saved.text

            # Verify DB stores ciphertext (not plaintext) and audit log omits secrets
            with session_scope(app.state.sessions) as session:
                row = session.get(FutuSetting, 1)
                assert row is not None
                assert row.encrypted_private_key is not None
                assert row.encrypted_private_key.startswith("v1:")
                assert "BEGIN PRIVATE KEY" not in row.encrypted_private_key
                audits = session.scalars(
                    select(AuditLog).where(AuditLog.action == "futu_config_update")
                ).all()
                assert len(audits) == 1
                assert "BEGIN PRIVATE KEY" not in (audits[0].detail_json or "")
                assert "my-app-key-1234" not in (audits[0].detail_json or "")

            # Worker hot-reloads new config version and flips /api/health to ok promptly
            for _ in range(30):
                health = alice.get("/api/health").json()
                if health["futu"]["status"] == "ok":
                    break
                time.sleep(0.1)
            assert alice.get("/api/health").json()["futu"] == {
                "status": "ok",
                "detail": None,
            }
            assert managed.time_semantics == "bar_end"
            assert quota_calls[-1]["X-Api-Key"] == "my-app-key-1234"

            # Updating non-secret field preserves existing AppKey & encrypted private key
            kept = alice.put(
                "/api/admin/futu/config",
                headers=HEADERS,
                json={
                    "api_base": "https://webapi.futunn.com",
                    "sign_alg": "Ed25519",
                    "rate_limit_per_30s": 25,
                    "time_key_semantics": "bar_start",
                },
            )
            assert kept.status_code == 200
            assert kept.json()["config"]["api_key_masked"] == "my-a…1234"
            assert kept.json()["config"]["has_private_key"] is True
            assert kept.json()["config"]["rate_limit_per_30s"] == 25
            assert managed.time_semantics == "bar_start"

            # Switching sign_alg without supplying matching key is rejected
            mismatch_saved = alice.put(
                "/api/admin/futu/config",
                headers=HEADERS,
                json={
                    "api_base": "https://webapi.futunn.com",
                    "sign_alg": "RSA-SHA256",
                    "rate_limit_per_30s": 25,
                    "time_key_semantics": "bar_start",
                },
            )
            assert mismatch_saved.status_code == 422

            # Reset to env defaults via DELETE
            reset = alice.delete("/api/admin/futu/config", headers=HEADERS)
            assert reset.status_code == 200
            assert reset.json()["config"]["source"] == "env"
            assert reset.json()["config"]["has_private_key"] is False

            # Worker hot-reloads reset back to unconfigured env
            for _ in range(30):
                health = alice.get("/api/health").json()
                if health["futu"]["status"] == "down":
                    break
                time.sleep(0.1)
            assert alice.get("/api/health").json()["futu"]["status"] == "down"

        # Removing alice from admin group downgrades role on next YPASS login
        with closing(_login(stack, sub="alice", groups=["backtest"])) as downgraded:
            assert downgraded.get("/api/me").json()["role"] == "user"
            assert downgraded.get("/api/admin/futu").status_code == 403
    finally:
        stop.set()
        worker.join(5)
        managed.close()
        server.should_exit = True
        oidc.stop()


def test_futu_config_decrypt_error_is_surfaced_cleanly(tmp_path: Path) -> None:
    from backtest.clock import utcnow
    from backtest.data.futu_config import (
        encrypt_private_key,
        load_effective_futu_config,
    )
    from backtest.db.migrate import upgrade_database
    from backtest.db.session import make_session_factory

    db_url = f"sqlite:///{tmp_path / 'app.db'}"
    upgrade_database(db_url)
    factory = make_session_factory(db_url)
    old_settings = Settings(
        data_dir=tmp_path,
        session_secret="x" * 32,
    )
    encrypted = encrypt_private_key(_ed25519_pem(), old_settings)
    with session_scope(factory) as session:
        session.add(
            FutuSetting(
                id=1,
                api_base="https://webapi.futunn.com",
                api_key="app-key",
                encrypted_private_key=encrypted,
                sign_alg="Ed25519",
                rate_limit_per_30s=40,
                time_key_semantics="bar_start",
                version=1,
                updated_by="alice",
                updated_at=utcnow(),
            )
        )

    rotated_settings = Settings(
        data_dir=tmp_path,
        session_secret="y" * 32,
    )
    with session_scope(factory) as session:
        effective = load_effective_futu_config(session, rotated_settings)
        assert effective.decrypt_error is not None
        assert "解密失败" in effective.decrypt_error


def test_admin_configures_massive_tiingo_and_quote_order(tmp_path: Path) -> None:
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
        session_secret="b" * 32,
        oidc_issuer=issuer,
        oidc_client_id="backtest",
        oidc_client_secret="backtest-secret",
        oidc_admin_groups="backtest-admin",
        massive_api_key="",
        tiingo_api_token="",
        futu_api_key="",
    )
    seen: list[str] = []

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, body
        seen.append(f"{headers.get('Authorization', '')} {url}")
        if "tiingo" in url:
            return HttpResult(200, {}, {"message": "ok"})
        return HttpResult(200, {}, {"status": "OK", "results": {"ticker": "AAPL"}})

    app = create_app(settings)
    app.state.massive_test_sender = sender
    app.state.tiingo_test_sender = sender
    quote = app.state.quote_client
    server, _ = _serve(app, port=port, cert=cert, key=key)
    stack = {"base": base, "provider": oidc}
    secret = "massive-secret-key-1234"
    token = "tiingo-secret-token-9876"
    try:
        with closing(_login(stack, sub="bob", groups=["backtest"])) as bob:
            assert bob.get("/api/admin/sources").status_code == 403
            assert (
                bob.put(
                    "/api/admin/sources/policy",
                    headers=HEADERS,
                    json={
                        "priority": ["futu", "massive", "tiingo"],
                        "enabled": {"futu": True, "massive": True, "tiingo": True},
                    },
                ).status_code
                == 403
            )
            assert (
                bob.put(
                    "/api/admin/sources/massive",
                    headers=HEADERS,
                    json={"api_key": secret},
                ).status_code
                == 403
            )
            assert (
                bob.post(
                    "/api/admin/sources/massive/test", headers=HEADERS, json={}
                ).status_code
                == 403
            )

        with closing(
            _login(stack, sub="alice", groups=["backtest", "backtest-admin"])
        ) as alice:
            initial = alice.get("/api/admin/sources")
            assert initial.status_code == 200
            body = initial.json()
            assert body["priority"] == ["futu", "massive", "tiingo"]
            assert body["policy_source"] == "env"
            assert body["massive"]["has_api_key"] is False
            assert body["tiingo"]["source"] == "env"
            assert body["connections"]["futu"]["status"] == "unknown"
            assert quote.configured is False
            version = quote.config_version()

            rejected = alice.put(
                "/api/admin/sources/massive",
                headers=HEADERS,
                json={"api_base": "not-a-url", "api_key": secret},
            )
            assert rejected.status_code == 422

            draft = alice.post(
                "/api/admin/sources/massive/test",
                headers=HEADERS,
                json={"api_key": "draft-key-abcdef", "rate_limit": 9},
            )
            assert draft.status_code == 200
            assert draft.json()["ok"] is True
            assert seen[-1].startswith("Bearer draft-key-abcdef ")
            assert (
                alice.get("/api/admin/sources").json()["massive"]["has_api_key"]
                is False
            )

            saved = alice.put(
                "/api/admin/sources/massive",
                headers=HEADERS,
                json={
                    "api_base": "https://api.massive.com",
                    "api_key": secret,
                    "rate_limit_per_minute": 7,
                },
            )
            assert saved.status_code == 200
            massive = saved.json()["massive"]
            assert massive["source"] == "database"
            assert massive["has_api_key"] is True
            assert massive["api_key_masked"] == "mass…1234"
            assert massive["rate_limit"] == 7
            assert secret not in saved.text
            assert quote.configured is True
            assert quote.config_version() != version

            kept = alice.put(
                "/api/admin/sources/massive",
                headers=HEADERS,
                json={
                    "api_base": "https://api.massive.com",
                    "rate_limit_per_minute": 8,
                },
            )
            assert kept.json()["massive"]["api_key_masked"] == "mass…1234"
            assert kept.json()["massive"]["rate_limit"] == 8

            checked = alice.post(
                "/api/admin/sources/massive/test", headers=HEADERS, json={}
            )
            assert checked.json()["ok"] is True
            assert checked.json()["message"] == "Massive 连接成功。"
            assert seen[-1].startswith(f"Bearer {secret} ")

            cleared = alice.put(
                "/api/admin/sources/massive",
                headers=HEADERS,
                json={"api_base": "https://api.massive.com", "clear_api_key": True},
            )
            assert cleared.json()["massive"]["has_api_key"] is False
            reset = alice.delete("/api/admin/sources/massive", headers=HEADERS)
            assert reset.json()["massive"]["source"] == "env"

            tiingo = alice.put(
                "/api/admin/sources/tiingo",
                headers=HEADERS,
                json={
                    "api_base": "https://api.tiingo.com",
                    "api_key": token,
                    "rate_limit_per_hour": 40,
                },
            )
            assert tiingo.status_code == 200
            assert tiingo.json()["tiingo"]["api_key_masked"] == "tiin…9876"
            assert token not in tiingo.text
            tested = alice.post(
                "/api/admin/sources/tiingo/test", headers=HEADERS, json={}
            )
            assert tested.json() == {"ok": True, "message": "Tiingo 连接成功。"}
            assert f"Token {token} " in seen[-1]
            assert "token=" not in seen[-1].lower()

            ordered = alice.put(
                "/api/admin/sources/policy",
                headers=HEADERS,
                json={
                    "priority": ["tiingo", "futu", "massive"],
                    "enabled": {"futu": True, "massive": False, "tiingo": True},
                },
            )
            assert ordered.status_code == 200
            assert ordered.json()["priority"] == ["tiingo", "futu", "massive"]
            assert ordered.json()["enabled"]["massive"] is False
            assert ordered.json()["policy_source"] == "database"
            duplicate = alice.put(
                "/api/admin/sources/policy",
                headers=HEADERS,
                json={
                    "priority": ["futu", "futu", "massive"],
                    "enabled": {"futu": True, "massive": True, "tiingo": True},
                },
            )
            assert duplicate.status_code == 422

        with session_scope(app.state.sessions) as session:
            actions = set(session.scalars(select(AuditLog.action)).all())
        assert {
            "massive_config_update",
            "massive_config_reset",
            "tiingo_config_update",
            "quote_policy_update",
        } <= actions
    finally:
        server.should_exit = True
        oidc.stop()
