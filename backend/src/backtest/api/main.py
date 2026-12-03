import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from backtest.config import Settings

logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: Literal["ok"]


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(level=settings.log_level)
        logger.info("Backtest API started (APP_ENV=%s)", settings.app_env)
        yield

    dev = settings.app_env == "dev"
    app = FastAPI(
        title="回测工作台 API",
        version="0.1.0",
        docs_url="/api/docs" if dev else None,
        openapi_url="/api/openapi.json" if dev else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.get("/api/health", operation_id="getHealth")
    def get_health() -> HealthResponse:
        return HealthResponse(status="ok")

    return app


app = create_app(Settings())
