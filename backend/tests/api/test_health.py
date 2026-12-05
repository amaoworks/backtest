import threading
import time
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backtest.api.main import create_app
from backtest.config import Settings
from backtest.db.models import Worker
from backtest.db.session import make_session_factory, session_scope
from backtest.jobs.worker import serve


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
        assert {"database", "worker", "opend"} <= set(body)
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404


@pytest.mark.anyio
async def test_development_exposes_openapi(tmp_path: Path) -> None:
    transport = ASGITransport(app=create_app(_settings(tmp_path, "dev")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/api/docs")).status_code == 200
        schema = await client.get("/api/openapi.json")
        assert schema.status_code == 200
        assert "/api/health" in schema.json()["paths"]
        assert "/api/jobs" in schema.json()["paths"]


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
