import threading
import time
from collections.abc import Mapping
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backtest.api.main import create_app
from backtest.clock import utcnow
from backtest.config import Settings
from backtest.data.futu_client import HttpResult
from backtest.data.quote_config import CompositeQuoteClient
from backtest.db.models import QuotePolicy, Worker
from backtest.db.session import make_session_factory, session_scope
from backtest.jobs.quote import QuoteRequests
from backtest.jobs.worker import _probe, serve


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _settings(tmp_path: Path, env: str) -> Settings:
    return Settings(
        app_env=env,  # type: ignore[arg-type]
        data_dir=tmp_path,
        public_url="http://testserver",
    )


@pytest.mark.anyio
async def test_health_is_public_in_production(tmp_path: Path) -> None:
    transport = ASGITransport(app=create_app(_settings(tmp_path, "prod")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/health")
        assert response.status_code == 200
        body = response.json()
        assert body["database"]["status"] == "ok"
        assert {"database", "worker", "futu"} <= set(body)
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404


@pytest.mark.anyio
async def test_development_exposes_openapi(tmp_path: Path) -> None:
    transport = ASGITransport(app=create_app(_settings(tmp_path, "dev")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/api/docs")).status_code == 200
        schema = await client.get("/api/openapi.json")
        assert schema.status_code == 200
        doc = schema.json()
        assert "/api/health" in doc["paths"]
        assert "/api/jobs" in doc["paths"]
        health_schema = doc["components"]["schemas"]["HealthResponse"]
        assert {"status", "database", "worker", "futu"} <= set(
            health_schema["properties"]
        )


@pytest.mark.parametrize(
    ("session_secret", "client_secret", "missing"),
    [
        ("", "", "SESSION_SECRET"),
        ("x" * 32, "", "OIDC_CLIENT_SECRET"),
    ],
)
def test_oidc_requires_configuration_before_creating_data(
    tmp_path: Path, session_secret: str, client_secret: str, missing: str
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        oidc_issuer="https://id.example.test",
        oidc_client_id="backtest",
        oidc_client_secret=client_secret,
        session_secret=session_secret,
    )
    with pytest.raises(RuntimeError, match=missing):
        create_app(settings)
    assert not settings.data_dir.exists()


class _QuietQuote:
    def history_rows(self, *_args: object, **_kwargs: object) -> list[object]:
        return []

    def quota(self, *, stop: threading.Event | None = None) -> None:
        del stop
        return None

    def ensure_quota(
        self, _code: str, _known: set[str], *, stop: threading.Event | None = None
    ) -> None:
        del stop

    def symbol(self, _code: str) -> None:
        return None


def test_idle_worker_refreshes_its_heartbeat(tmp_path: Path) -> None:
    settings = _settings(tmp_path, "dev")
    create_app(settings, quote_client=_QuietQuote())  # type: ignore[arg-type]
    stop = threading.Event()
    thread = threading.Thread(
        target=serve,
        args=(settings, _QuietQuote(), stop),
        daemon=True,
    )
    thread.start()
    time.sleep(6)
    stop.set()
    thread.join(5)
    with session_scope(make_session_factory(settings.sqlite_url())) as session:
        worker = session.scalar(select(Worker))
        assert worker is not None
        assert (worker.heartbeat_at - worker.started_at).total_seconds() >= 3


@pytest.mark.anyio
async def test_worker_probe_updates_futu_health_immediately(tmp_path: Path) -> None:
    from backtest.data.futu_client import FutuQuoteClient, Quota

    # 1. Unconfigured WebAPI client reports clear detail without waiting 60s
    unconfigured_dir = tmp_path / "unconfigured"
    settings = _settings(unconfigured_dir, "dev")
    unconfigured = FutuQuoteClient(api_key="", private_key_pem="", sync_clock=False)
    app = create_app(settings, quote_client=unconfigured)
    stop = threading.Event()
    thread = threading.Thread(
        target=serve, args=(settings, unconfigured, stop), daemon=True
    )
    thread.start()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            body: dict[str, object] = {}
            for _ in range(30):
                body = (await client.get("/api/health")).json()
                futu = body.get("futu")
                if isinstance(futu, dict) and futu.get("detail") != "尚未检查富途行情":
                    break
                time.sleep(0.1)
            assert body["worker"] == {"status": "ok", "detail": None}
            assert body["futu"] == {
                "status": "down",
                "detail": "未配置富途 WebAPI 的 AppKey 或私钥。",
            }
    finally:
        stop.set()
        thread.join(5)

    # 2. Healthy quote client reports futu.status == "ok"
    class _HealthyQuote(_QuietQuote):
        def quota(self, *, stop: threading.Event | None = None) -> Quota:  # type: ignore[override]
            del stop
            return Quota(3, 97, frozenset())

    healthy_dir = tmp_path / "healthy"
    healthy_settings = _settings(healthy_dir, "dev")
    healthy_quote = _HealthyQuote()
    healthy_app = create_app(healthy_settings, quote_client=healthy_quote)  # type: ignore[arg-type]
    stop = threading.Event()
    thread = threading.Thread(
        target=serve, args=(healthy_settings, healthy_quote, stop), daemon=True
    )
    thread.start()
    try:
        transport = ASGITransport(app=healthy_app)
        async with AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            body = {}
            for _ in range(30):
                body = (await client.get("/api/health")).json()
                futu = body.get("futu")
                if isinstance(futu, dict) and futu.get("status") == "ok":
                    break
                time.sleep(0.1)
            assert body["futu"] == {"status": "ok", "detail": None}
    finally:
        stop.set()
        thread.join(5)


@pytest.mark.anyio
async def test_composite_health_is_online_when_any_source_is_fresh(
    tmp_path: Path,
) -> None:
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path,
        public_url="http://testserver",
        futu_api_key="",
        massive_api_key="",
        tiingo_api_token="",
    )
    app = create_app(settings)
    now = utcnow()
    with session_scope(app.state.sessions) as session:
        session.add(
            Worker(
                id="worker-1",
                started_at=now,
                heartbeat_at=now,
                version="test",
                futu_status="down",
                futu_detail="未配置富途 WebAPI 的 AppKey 或私钥。",
                futu_checked_at=now,
                massive_status="ok",
                massive_checked_at=now,
                tiingo_status="down",
                tiingo_detail="Tiingo API Token 无效。",
                tiingo_checked_at=now,
            )
        )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        body = (await client.get("/api/health")).json()
    assert body["futu"] == {"status": "ok", "detail": "Massive 在线"}


@pytest.mark.anyio
async def test_unconfigured_composite_names_the_quote_sources(tmp_path: Path) -> None:
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path,
        public_url="http://testserver",
        futu_api_key="",
        massive_api_key="",
        tiingo_api_token="",
    )
    app = create_app(settings)
    stop = threading.Event()
    thread = threading.Thread(
        target=serve, args=(settings, app.state.quote_client, stop), daemon=True
    )
    thread.start()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            body: dict[str, object] = {}
            for _ in range(30):
                body = (await client.get("/api/health")).json()
                futu = body.get("futu")
                if isinstance(futu, dict) and futu.get("detail") != "尚未检查富途行情":
                    break
                time.sleep(0.1)
            assert body["futu"] == {
                "status": "down",
                "detail": "未配置行情源。请在管理后台填写富途、Massive 或 Tiingo。",
            }
    finally:
        stop.set()
        thread.join(5)


@pytest.mark.anyio
async def test_disabling_the_last_source_clears_online_status(tmp_path: Path) -> None:
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path,
        public_url="http://testserver",
        futu_api_key="",
        massive_api_key="",
        tiingo_api_token="mock-token",
    )
    app = create_app(settings)
    factory = app.state.sessions

    def sender(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> HttpResult:
        del method, url, headers, body
        return HttpResult(200, {}, {})

    composite = CompositeQuoteClient(factory, settings, tiingo_sender=sender)
    now = utcnow()
    with session_scope(factory) as session:
        session.add(Worker(id="worker-1", started_at=now, heartbeat_at=now))
    requests = QuoteRequests()
    stop = threading.Event()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        _probe(
            factory, "worker-1", composite, requests, stop, logged_unconfigured=[False]
        )
        healthy = (await client.get("/api/health")).json()
        assert healthy["futu"] == {"status": "ok", "detail": "Tiingo 在线"}
        with session_scope(factory) as session:
            session.add(
                QuotePolicy(
                    id=1,
                    priority="futu,massive,tiingo",
                    futu_enabled=0,
                    massive_enabled=0,
                    tiingo_enabled=0,
                    updated_at=utcnow(),
                )
            )
        _probe(
            factory, "worker-1", composite, requests, stop, logged_unconfigured=[False]
        )
        offline = (await client.get("/api/health")).json()
        assert offline["futu"]["status"] == "down"
        with session_scope(factory) as session:
            worker = session.get(Worker, "worker-1")
            assert worker is not None
            assert [
                worker.futu_status,
                worker.massive_status,
                worker.tiingo_status,
            ] == [
                "off",
                "off",
                "off",
            ]
    composite.close()


def test_migration_0003_renames_legacy_worker_opend_columns(tmp_path: Path) -> None:
    import sqlite3

    from backtest.db.migrate import upgrade_database

    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
        )
        conn.execute(
            "INSERT INTO alembic_version (version_num) VALUES ('0002_watchlist_strategies')"
        )
        conn.execute(
            """
            CREATE TABLE workers (
                id VARCHAR NOT NULL PRIMARY KEY,
                started_at DATETIME NOT NULL,
                heartbeat_at DATETIME NOT NULL,
                version VARCHAR,
                opend_status VARCHAR,
                quota_used INTEGER,
                quota_remaining INTEGER,
                opend_checked_at DATETIME
            )
            """
        )
        conn.execute(
            """
            INSERT INTO workers (
                id, started_at, heartbeat_at, version, opend_status,
                quota_used, quota_remaining, opend_checked_at
            ) VALUES (
                'w1', '2026-12-06 00:00:00', '2026-12-06 00:01:00', '0.1.0',
                'ok', 5, 95, '2026-12-06 00:01:00'
            )
            """
        )

    upgrade_database(f"sqlite:///{db_path}")

    with sqlite3.connect(db_path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(workers)").fetchall()}
        assert {"futu_status", "futu_checked_at", "futu_detail"} <= cols
        assert "opend_status" not in cols
        assert "opend_checked_at" not in cols
        row = conn.execute(
            "SELECT futu_status, futu_checked_at, futu_detail, quota_used, quota_remaining FROM workers WHERE id = 'w1'"
        ).fetchone()
        assert row == ("ok", "2026-12-06 00:01:00", None, 5, 95)
