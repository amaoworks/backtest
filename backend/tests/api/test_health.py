import pytest
from httpx import ASGITransport, AsyncClient

from backtest.api.main import create_app
from backtest.config import Settings


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_health_is_public_in_production() -> None:
    transport = ASGITransport(app=create_app(Settings(app_env="prod")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404


@pytest.mark.anyio
async def test_development_exposes_openapi() -> None:
    transport = ASGITransport(app=create_app(Settings(app_env="dev")))
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get("/api/docs")).status_code == 200
        schema = await client.get("/api/openapi.json")
        assert schema.status_code == 200
        assert "/api/health" in schema.json()["paths"]
