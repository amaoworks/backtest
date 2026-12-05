import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import yaml
from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from backtest.api.errors import ApiError, error_response
from backtest.api.routes import health_payload, router
from backtest.auth.allowlist import load_allowlist
from backtest.config import Settings
from backtest.data.futu_client import FutuQuoteClient, HistoryClient
from backtest.db.migrate import upgrade_database
from backtest.db.session import make_session_factory

logger = logging.getLogger(__name__)


class ComponentStatus(BaseModel):
    status: str
    detail: str | None = None


class HealthResponse(BaseModel):
    status: str
    database: ComponentStatus
    worker: ComponentStatus
    opend: ComponentStatus


def _oauth(settings: Settings) -> OAuth:
    oauth = OAuth()
    if not settings.oidc_issuer:
        return oauth

    if len(settings.session_secret.strip().encode()) < 32:
        raise RuntimeError("OIDC 启用时 SESSION_SECRET 至少需要 32 字节。")
    if not settings.oidc_client_id.strip() or not settings.oidc_client_secret.strip():
        raise RuntimeError("OIDC 启用时必须设置 OIDC_CLIENT_ID 和 OIDC_CLIENT_SECRET。")
    try:
        allowlist = load_allowlist(settings.allowlist_file)
    except (OSError, ValueError, yaml.YAMLError):
        raise RuntimeError("ALLOWLIST_FILE 必须指向可读取的准入名单 YAML。") from None
    if allowlist.issuer != settings.oidc_issuer:
        raise RuntimeError("准入名单的 issuer 必须与 OIDC_ISSUER 一致。")

    oauth.register(
        name="ypass",
        server_metadata_url=f"{settings.oidc_issuer.rstrip('/')}/.well-known/openid-configuration",
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret,
        client_kwargs={
            "scope": "openid profile email groups",
            "token_endpoint_auth_method": "client_secret_post",
            "code_challenge_method": "S256",
        },
    )
    return oauth


def prepare_runtime(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    for name in ("cache", "snapshots", "results", "uploads", "failed"):
        (settings.data_dir / name).mkdir(parents=True, exist_ok=True)
    upgrade_database(settings.sqlite_url())


def create_app(
    settings: Settings,
    *,
    quote_client: HistoryClient | None = None,
) -> FastAPI:
    oauth = _oauth(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(level=settings.log_level)
        prepare_runtime(settings)
        app.state.sessions = make_session_factory(settings.sqlite_url())
        logger.info("Backtest API started (APP_ENV=%s)", settings.app_env)
        yield

    prepare_runtime(settings)
    dev = settings.app_env == "dev"
    app = FastAPI(
        title="回测工作台 API",
        version=settings.app_version,
        docs_url="/api/docs" if dev else None,
        openapi_url="/api/openapi.json" if dev else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.sessions = make_session_factory(settings.sqlite_url())
    app.state.quote_client = quote_client or FutuQuoteClient(
        settings.futu_opend_host,
        settings.futu_opend_port,
        rate_limit=settings.futu_rate_limit_per_30s,
    )
    app.state.oauth = oauth
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret or secrets.token_urlsafe(32),
        session_cookie="bt_oidc",
        max_age=600,
        same_site="lax",
        https_only=settings.public_url.startswith("https"),
    )
    app.middleware("http")(_csrf(settings))
    app.include_router(router)

    @app.get("/api/health", operation_id="getHealth")
    def get_health(request: Request) -> JSONResponse:
        status, body = health_payload(request)
        return JSONResponse(body, status_code=status)

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        message = "请求格式错误。"
        field = None
        if exc.errors():
            message = str(exc.errors()[0].get("msg") or message)
            loc = exc.errors()[0].get("loc") or ()
            field = ".".join(str(item) for item in loc if item != "body")
        details: dict[str, object] | None = {"field": field} if field else None
        return error_response(422, "VALIDATION_ERROR", message, details)

    return app


def _csrf(settings: Settings) -> Callable:
    async def middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        } and request.url.path.startswith("/api"):
            origin = request.headers.get("origin")
            marker = request.headers.get("x-requested-with")
            if marker != "backtest" or origin != settings.public_url:
                return error_response(403, "CSRF_REJECTED", "请求被拒绝。")
        return await call_next(request)

    return middleware


app = create_app(Settings())
