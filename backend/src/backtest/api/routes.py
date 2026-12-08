import gzip
import hashlib
import json
import logging
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from backtest.clock import (
    ABSOLUTE_SESSION,
    FUTU_HEALTH,
    IDLE_SESSION,
    WORKER_HEALTH,
    isoformat,
    utcnow,
)
from backtest.config import Settings
from backtest.data.csv_import import parse_csv
from backtest.data.errors import DataError
from backtest.data.futu_config import (
    EffectiveFutuConfig,
    build_futu_client,
    can_encrypt_private_key,
    decrypt_private_key,
    encrypt_private_key,
    load_effective_futu_config,
    normalize_api_base,
    public_futu_config,
    validate_private_key_pem,
)
from backtest.data.massive_client import MassiveQuoteClient
from backtest.data.parquet_io import write_bars
from backtest.data.quote_config import (
    load_massive_config,
    load_quote_policy,
    load_tiingo_config,
    public_policy,
    public_token_config,
)
from backtest.data.snapshot import Adjustment, Snapshot
from backtest.data.symbols import CATALOG_BY_CODE, normalize_us_symbol, search_catalog
from backtest.data.tiingo_client import TiingoQuoteClient
from backtest.db.models import (
    AuditLog,
    CoverageSegment,
    FutuSetting,
    Job,
    MassiveSetting,
    QuotePolicy,
    ResultRecord,
    SavedStrategy,
    SharedStrategy,
    TiingoSetting,
    Upload,
    User,
    UserSymbol,
    Worker,
)
from backtest.db.models import Session as SessionRow
from backtest.db.session import session_scope
from backtest.ids import new_id
from backtest.results.export import read_json, trades_csv
from backtest.strategies.catalog import CatalogStrategy, strategy_catalog
from backtest.strategies.registry import strategies as strategy_registry
from backtest.strategies.schemas import Period, RunConfig, Strategy

from .errors import ApiError, validation_message

router = APIRouter()
logger = logging.getLogger(__name__)
_SYMBOL = re.compile(r"US\.[A-Z][A-Z0-9.]{0,15}")


@dataclass(frozen=True, slots=True)
class Principal:
    id: str
    issuer: str
    sub: str
    username: str | None
    display_name: str | None
    role: str


class DataIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["futu", "upload"]
    symbol: str | None = None
    period: Literal["1d", "5m"] | None = None
    adjustment: Literal["qfq", "none"] | None = None
    upload_id: str | None = None


class JobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Annotated[str | None, Field(max_length=48)] = None
    data: DataIn
    start: date
    end: date
    capital: Annotated[float, Field(ge=1, le=1_000_000_000)]
    fee_bps: Annotated[float, Field(ge=0, le=100)] = 1
    slippage_bps: Annotated[float, Field(ge=0, le=100)] = 2
    strategy: Strategy


class WatchlistImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: Annotated[list[str], Field(min_length=1, max_length=50)]


class SavedStrategyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=48)]
    description: Annotated[str | None, Field(max_length=200)] = None
    period: Literal["1d", "5m"]
    capital: Annotated[float, Field(ge=1, le=1_000_000_000)] = 25000
    fee_bps: Annotated[float, Field(ge=0, le=100)] = 1
    slippage_bps: Annotated[float, Field(ge=0, le=100)] = 2
    strategy: Strategy


class StrategySnapshotOut(BaseModel):
    id: str
    name: str
    description: str | None
    strategy_id: str
    params: dict[str, Any]
    period: Period
    capital: float
    fee_bps: float
    slippage_bps: float
    created_at: str | None
    updated_at: str | None


class SavedStrategyOut(StrategySnapshotOut):
    shared_id: str | None
    imported_from_id: str | None


class SavedStrategyListOut(BaseModel):
    items: list[SavedStrategyOut]


class PlazaShareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_preset_id: str | None = None
    name: Annotated[str | None, Field(max_length=48)] = None
    description: Annotated[str | None, Field(max_length=200)] = None
    strategy: Strategy | None = None
    period: Period | None = None
    capital: Annotated[float | None, Field(ge=1, le=1_000_000_000)] = None
    fee_bps: Annotated[float | None, Field(ge=0, le=100)] = None
    slippage_bps: Annotated[float | None, Field(ge=0, le=100)] = None


class PlazaItemOut(StrategySnapshotOut):
    author_name: str
    is_mine: bool
    can_delete: bool
    imports_count: int
    source_preset_id: str | None
    imported_preset_id: str | None


class PlazaListOut(BaseModel):
    items: list[PlazaItemOut]
    total: int


class PlazaImportOut(BaseModel):
    preset: SavedStrategyOut
    item: PlazaItemOut
    already_imported: bool


class PlazaDeleteOut(BaseModel):
    deleted: bool


class AdminFutuConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_base: Annotated[str, Field(min_length=1, max_length=256)] = (
        "https://webapi.futunn.com"
    )
    api_key: Annotated[str | None, Field(max_length=256)] = None
    private_key_pem: Annotated[str | None, Field(max_length=16384)] = None
    clear_private_key: bool = False
    sign_alg: Literal["Ed25519", "RSA-SHA256"] = "Ed25519"
    rate_limit_per_30s: Annotated[int, Field(ge=1, le=100)] = 40
    time_key_semantics: Literal["bar_start", "bar_end"] = "bar_start"


class AdminFutuTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_base: Annotated[str | None, Field(max_length=256)] = None
    api_key: Annotated[str | None, Field(max_length=256)] = None
    private_key_pem: Annotated[str | None, Field(max_length=16384)] = None
    clear_private_key: bool = False
    sign_alg: Literal["Ed25519", "RSA-SHA256"] | None = None
    rate_limit_per_30s: Annotated[int | None, Field(ge=1, le=100)] = None


class AdminMassiveConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_base: Annotated[str, Field(min_length=1, max_length=256)] = (
        "https://api.massive.com"
    )
    api_key: Annotated[str | None, Field(max_length=256)] = None
    clear_api_key: bool = False
    rate_limit_per_minute: Annotated[int, Field(ge=1, le=300)] = 5


class AdminTiingoConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_base: Annotated[str, Field(min_length=1, max_length=256)] = (
        "https://api.tiingo.com"
    )
    api_key: Annotated[str | None, Field(max_length=256)] = None
    clear_api_key: bool = False
    rate_limit_per_hour: Annotated[int, Field(ge=1, le=20_000)] = 50


class AdminTokenTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_base: Annotated[str | None, Field(max_length=256)] = None
    api_key: Annotated[str | None, Field(max_length=256)] = None
    clear_api_key: bool = False
    rate_limit: Annotated[int | None, Field(ge=1, le=20_000)] = None


class AdminQuotePolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: Annotated[
        list[Literal["futu", "massive", "tiingo"]],
        Field(min_length=3, max_length=3),
    ]
    enabled: dict[Literal["futu", "massive", "tiingo"], bool]


def _factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.sessions


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def audit(
    session: Session,
    user_id: str | None,
    action: str,
    target: str | None,
    detail: dict[str, object] | None,
    ip: str | None,
) -> None:
    session.add(
        AuditLog(
            user_id=user_id,
            action=action,
            target=target,
            detail_json=None
            if detail is None
            else json.dumps(detail, ensure_ascii=False),
            ip=ip,
            created_at=utcnow(),
        )
    )


def principal(request: Request) -> Principal:
    token = request.cookies.get("bt_session")
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "请先登录。")
    digest = hashlib.sha256(token.encode()).hexdigest()
    now = utcnow()
    with session_scope(_factory(request)) as session:
        row = session.get(SessionRow, digest)
        if (
            row is None
            or row.expires_at <= now
            or row.created_at + ABSOLUTE_SESSION <= now
        ):
            if row is not None:
                session.delete(row)
            raise ApiError(401, "UNAUTHENTICATED", "请先登录。")
        user = session.get(User, row.user_id)
        if user is None:
            raise ApiError(401, "UNAUTHENTICATED", "请先登录。")
        row.last_seen_at = now
        row.expires_at = min(now + IDLE_SESSION, row.created_at + ABSOLUTE_SESSION)
        return Principal(
            user.id, user.issuer, user.sub, user.username, user.display_name, user.role
        )


def _client_ip(request: Request) -> str | None:
    if request.client is None:
        return None
    return request.client.host


def _owned_job(session: Session, owner_id: str, job_id: str) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.owner_id != owner_id or job.deleted_at is not None:
        raise ApiError(404, "NOT_FOUND", "找不到该回测。")
    return job


def _owned_upload(session: Session, owner_id: str, upload_id: str) -> Upload:
    upload = session.get(Upload, upload_id)
    if upload is None or upload.owner_id != owner_id or upload.deleted_at is not None:
        raise ApiError(404, "NOT_FOUND", "找不到该上传文件。")
    return upload


def _safe_next(value: str) -> str:
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def _queue_position(session: Session, job: Job) -> int | None:
    if job.status != "queued":
        return None
    ahead = session.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            Job.status == "queued",
            Job.deleted_at.is_(None),
            Job.created_at < job.created_at,
        )
    )
    return int(ahead or 0) + 1


def _public_job(session: Session, job: Job, *, detail: bool) -> dict[str, object]:
    record = session.get(ResultRecord, job.id) if job.status == "succeeded" else None
    summary_doc = None if record is None else json.loads(record.summary_json)
    body: dict[str, object] = {
        "id": job.id,
        "status": job.status,
        "stage": job.stage,
        "queue_position": _queue_position(session, job),
        "label": job.label,
        "strategy": job.strategy,
        "symbol": job.symbol,
        "period": job.period,
        "start_date": job.start_date,
        "end_date": job.end_date,
        "capital": job.capital,
        "created_at": isoformat(job.created_at),
        "started_at": isoformat(job.started_at),
        "finished_at": isoformat(job.finished_at),
        "error": None
        if job.error_code is None
        else {"code": job.error_code, "message": job.error_message},
        "summary": None if summary_doc is None else summary_doc["summary"],
        "compare_key": job.compare_key,
        "benchmark_key": job.benchmark_key,
    }
    if detail:
        body["config"] = json.loads(job.config_json)
        dates: list[str] = []
        overview_path = None if record is None else Path(record.dir) / "overview.json"
        if overview_path is not None and overview_path.exists():
            dates = [str(item["date"]) for item in read_json(overview_path)]
        body["dates"] = dates
    return body


@router.get("/api/auth/login", operation_id="login")
async def login(request: Request, next: str = "/") -> RedirectResponse:
    settings = _settings(request)
    oauth = request.app.state.oauth
    if not settings.oidc_issuer or not hasattr(oauth, "ypass"):
        raise ApiError(503, "DATA_SOURCE_UNAVAILABLE", "登录服务未配置。")
    destination = _safe_next(next)
    request.session["next"] = destination
    redirect_uri = f"{settings.public_url}/api/auth/callback"
    return await oauth.ypass.authorize_redirect(
        request, redirect_uri, nonce=secrets.token_urlsafe(16)
    )


@router.get("/api/auth/callback", operation_id="authCallback")
async def auth_callback(request: Request) -> Response:
    settings = _settings(request)
    try:
        token = await request.app.state.oauth.ypass.authorize_access_token(request)
    except Exception as error:
        raise ApiError(401, "UNAUTHENTICATED", "登录失败。") from error
    info = token.get("userinfo") or {}
    sub = info.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise ApiError(401, "UNAUTHENTICATED", "YPASS 未返回有效的用户标识。")
    username = str(info.get("preferred_username") or "")
    name = str(info.get("name") or username or sub)
    email = info.get("email")
    groups = _extract_groups(info, token)
    role = "admin" if bool(settings.admin_groups() & groups) else "user"
    now = utcnow()
    user_id = new_id()
    with session_scope(_factory(request)) as session:
        user = session.scalar(
            select(User).where(User.issuer == settings.oidc_issuer, User.sub == sub)
        )
        if user is None:
            user = User(
                id=user_id,
                issuer=settings.oidc_issuer,
                sub=sub,
                username=username or None,
                email=str(email) if email else None,
                display_name=name,
                role=role,
                created_at=now,
                last_login_at=now,
            )
            session.add(user)
            session.flush()
        else:
            user.username = username or user.username
            user.display_name = name
            user.email = str(email) if email else user.email
            user.role = role
            user.last_login_at = now
        user_id = user.id
        raw = secrets.token_urlsafe(32)
        session.add(
            SessionRow(
                id_hash=hashlib.sha256(raw.encode()).hexdigest(),
                user_id=user_id,
                id_token=token.get("id_token"),
                created_at=now,
                last_seen_at=now,
                expires_at=now + IDLE_SESSION,
                user_agent=request.headers.get("user-agent"),
                ip=_client_ip(request),
            )
        )
        audit(session, user_id, "login", user_id, None, _client_ip(request))
    destination = _safe_next(str(request.session.get("next") or "/"))
    response = RedirectResponse(destination, status_code=302)
    response.set_cookie(
        "bt_session",
        raw,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
        max_age=int(ABSOLUTE_SESSION.total_seconds()),
    )
    return response


@router.post("/api/auth/logout", operation_id="logout")
async def logout(request: Request) -> JSONResponse:
    settings = _settings(request)
    user = principal(request)
    token = request.cookies.get("bt_session", "")
    digest = hashlib.sha256(token.encode()).hexdigest()
    id_token = ""
    with session_scope(_factory(request)) as session:
        row = session.get(SessionRow, digest)
        if row is not None:
            id_token = row.id_token or ""
            session.delete(row)
        audit(session, user.id, "logout", user.id, None, _client_ip(request))
    metadata = await request.app.state.oauth.ypass.load_server_metadata()
    query = urlencode(
        {
            "id_token_hint": id_token,
            "post_logout_redirect_uri": f"{settings.public_url}/",
            "client_id": settings.oidc_client_id,
        }
    )
    response = JSONResponse({"redirect": f"{metadata['end_session_endpoint']}?{query}"})
    response.delete_cookie("bt_session", path="/")
    return response


@router.get("/api/me", operation_id="getMe")
def me(request: Request) -> dict[str, str | None]:
    user = principal(request)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
    }


@router.get(
    "/api/strategies", operation_id="listStrategies", response_model_exclude_unset=True
)
def strategies(request: Request) -> list[CatalogStrategy]:
    principal(request)
    return strategy_catalog()


def _public_strategy_snapshot(row: SavedStrategy | SharedStrategy) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "strategy_id": row.strategy_id,
        "params": json.loads(row.params_json),
        "period": row.period,
        "capital": row.capital,
        "fee_bps": row.fee_bps,
        "slippage_bps": row.slippage_bps,
        "created_at": isoformat(row.created_at),
        "updated_at": isoformat(row.updated_at),
    }


def _public_saved_strategy(
    row: SavedStrategy, *, shared_id: str | None = None
) -> SavedStrategyOut:
    return SavedStrategyOut(
        **_public_strategy_snapshot(row),
        shared_id=shared_id,
        imported_from_id=row.imported_from_id,
    )


def _public_plaza_item(
    row: SharedStrategy,
    author: User | Principal,
    user: Principal,
    *,
    imported_preset_id: str | None,
) -> PlazaItemOut:
    is_mine = row.author_id == user.id
    return PlazaItemOut(
        **_public_strategy_snapshot(row),
        author_name=author.display_name or author.username or "量化用户",
        is_mine=is_mine,
        can_delete=is_mine or user.role == "admin",
        imports_count=row.imports_count,
        source_preset_id=row.source_preset_id if is_mine else None,
        imported_preset_id=imported_preset_id,
    )


def _validate_strategy_period(strategy: Strategy, period: str) -> None:
    definition = strategy_registry()[strategy.id]
    error = (
        definition.parameter_period_error(strategy.params, period)
        if period in definition.periods
        else definition.period_error
    )
    if error is not None:
        raise ApiError(422, "VALIDATION_ERROR", error, {"field": "period"})


def _saved_strategy_validation_error(error: ValidationError) -> ApiError:
    issue = error.errors()[0]
    field = ".".join(str(part) for part in issue["loc"]) or "strategy"
    return ApiError(
        422,
        "VALIDATION_ERROR",
        validation_message(issue, "策略参数无效。"),
        {"field": field},
    )


def _validate_saved_strategy(body: SavedStrategyIn) -> tuple[RunConfig, str]:
    name = body.name.strip()
    if not name:
        raise ApiError(422, "VALIDATION_ERROR", "请输入策略名称。", {"field": "name"})
    try:
        config = RunConfig.model_validate(
            {
                "start": date(2024, 1, 2),
                "end": date(2024, 1, 3),
                "capital": float(body.capital),
                "fee_bps": float(body.fee_bps),
                "slippage_bps": float(body.slippage_bps),
                "label": name,
                "strategy": body.strategy,
            }
        )
    except ValidationError as error:
        raise _saved_strategy_validation_error(error) from error
    _validate_strategy_period(config.strategy, body.period)
    return config, name


def _stored_strategy_input(
    row: SavedStrategy | SharedStrategy, *, overrides: PlazaShareIn | None = None
) -> SavedStrategyIn:
    try:
        params = json.loads(row.params_json)
    except ValueError as error:
        raise ApiError(
            422, "VALIDATION_ERROR", "策略参数无效。", {"field": "strategy"}
        ) from error
    values = {
        "name": row.name,
        "description": row.description,
        "strategy": {"id": row.strategy_id, "params": params},
        "period": row.period,
        "capital": row.capital,
        "fee_bps": row.fee_bps,
        "slippage_bps": row.slippage_bps,
    }
    if overrides is not None:
        values.update(
            overrides.model_dump(exclude={"source_preset_id"}, exclude_none=True)
        )
    try:
        return SavedStrategyIn.model_validate(values)
    except ValidationError as error:
        raise _saved_strategy_validation_error(error) from error


def _preset_share_id(session: Session, row: SavedStrategy) -> str | None:
    return session.scalar(
        select(SharedStrategy.id).where(
            SharedStrategy.author_id == row.owner_id,
            SharedStrategy.source_preset_id == row.id,
        )
    )


def _owned_saved_strategy(
    session: Session, owner_id: str, preset_id: str
) -> SavedStrategy:
    row = session.get(SavedStrategy, preset_id)
    if row is None or row.owner_id != owner_id:
        raise ApiError(404, "NOT_FOUND", "找不到该已保存策略。")
    return row


def _imported_preset(
    session: Session, owner_id: str, share_id: str
) -> SavedStrategy | None:
    return session.scalar(
        select(SavedStrategy).where(
            SavedStrategy.owner_id == owner_id,
            SavedStrategy.imported_from_id == share_id,
        )
    )


def _check_saved_strategy_quota(session: Session, owner_id: str) -> None:
    count = session.scalar(
        select(func.count())
        .select_from(SavedStrategy)
        .where(SavedStrategy.owner_id == owner_id)
    )
    if int(count or 0) >= 100:
        raise ApiError(429, "QUEUE_FULL", "保存的策略数量已达上限（100 个）。")


@router.get("/api/saved-strategies", operation_id="listSavedStrategies")
def list_saved_strategies(request: Request) -> SavedStrategyListOut:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        rows = session.scalars(
            select(SavedStrategy)
            .where(SavedStrategy.owner_id == user.id)
            .order_by(SavedStrategy.updated_at.desc(), SavedStrategy.id.desc())
        ).all()
        shared_ids = {
            preset_id: share_id
            for preset_id, share_id in session.execute(
                select(SharedStrategy.source_preset_id, SharedStrategy.id).where(
                    SharedStrategy.author_id == user.id,
                    SharedStrategy.source_preset_id.is_not(None),
                )
            )
        }
        return SavedStrategyListOut(
            items=[
                _public_saved_strategy(row, shared_id=shared_ids.get(row.id))
                for row in rows
            ]
        )


@router.post(
    "/api/saved-strategies", status_code=201, operation_id="createSavedStrategy"
)
def create_saved_strategy(body: SavedStrategyIn, request: Request) -> SavedStrategyOut:
    user = principal(request)
    config, name = _validate_saved_strategy(body)
    now = utcnow()
    preset_id = new_id()
    params_dump = config.strategy.params.model_dump(mode="json")
    with session_scope(_factory(request), immediate=True) as session:
        _check_saved_strategy_quota(session, user.id)
        row = SavedStrategy(
            id=preset_id,
            owner_id=user.id,
            name=name,
            description=body.description.strip() if body.description else None,
            strategy_id=config.strategy.id,
            params_json=json.dumps(params_dump, ensure_ascii=False),
            period=body.period,
            capital=config.capital,
            fee_bps=config.fee_bps,
            slippage_bps=config.slippage_bps,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        audit(
            session,
            user.id,
            "strategy_save",
            preset_id,
            {"strategy_id": config.strategy.id, "name": name},
            _client_ip(request),
        )
        return _public_saved_strategy(row)


@router.put("/api/saved-strategies/{preset_id}", operation_id="updateSavedStrategy")
def update_saved_strategy(
    preset_id: str, body: SavedStrategyIn, request: Request
) -> SavedStrategyOut:
    user = principal(request)
    config, name = _validate_saved_strategy(body)
    params_dump = config.strategy.params.model_dump(mode="json")
    with session_scope(_factory(request), immediate=True) as session:
        row = _owned_saved_strategy(session, user.id, preset_id)
        row.name = name
        row.description = body.description.strip() if body.description else None
        row.strategy_id = config.strategy.id
        row.params_json = json.dumps(params_dump, ensure_ascii=False)
        row.period = body.period
        row.capital = config.capital
        row.fee_bps = config.fee_bps
        row.slippage_bps = config.slippage_bps
        row.updated_at = utcnow()
        audit(
            session,
            user.id,
            "strategy_update",
            preset_id,
            {"strategy_id": config.strategy.id, "name": name},
            _client_ip(request),
        )
        return _public_saved_strategy(row, shared_id=_preset_share_id(session, row))


@router.delete("/api/saved-strategies/{preset_id}", operation_id="deleteSavedStrategy")
def delete_saved_strategy(preset_id: str, request: Request) -> dict[str, bool]:
    user = principal(request)
    with session_scope(_factory(request), immediate=True) as session:
        row = _owned_saved_strategy(session, user.id, preset_id)
        shares = session.scalars(
            select(SharedStrategy).where(
                SharedStrategy.author_id == user.id,
                SharedStrategy.source_preset_id == preset_id,
            )
        )
        for share in shares:
            share.source_preset_id = None
        session.delete(row)
        audit(session, user.id, "strategy_delete", preset_id, None, _client_ip(request))
    return {"deleted": True}


@router.get("/api/strategy-plaza", operation_id="listPlazaStrategies")
def list_plaza_strategies(
    request: Request,
    q: str = "",
    strategy_id: str = "",
    period: str = "",
    scope: Literal["all", "mine"] = "all",
    sort: Literal["recent", "popular"] = "recent",
    limit: int = 50,
) -> PlazaListOut:
    user = principal(request)
    query = select(SharedStrategy, User, func.count().over()).join(
        User, SharedStrategy.author_id == User.id
    )
    if q:
        query = query.where(
            or_(
                *(
                    func.casefold(column).contains(q.casefold(), autoescape=True)
                    for column in (
                        SharedStrategy.name,
                        SharedStrategy.description,
                        User.display_name,
                        User.username,
                    )
                )
            )
        )
    if strategy_id:
        query = query.where(SharedStrategy.strategy_id == strategy_id)
    if period:
        query = query.where(SharedStrategy.period == period)
    if scope == "mine":
        query = query.where(SharedStrategy.author_id == user.id)
    if sort == "popular":
        query = query.order_by(SharedStrategy.imports_count.desc())
    query = query.order_by(SharedStrategy.updated_at.desc(), SharedStrategy.id.desc())
    with session_scope(_factory(request)) as session:
        rows = session.execute(query.limit(max(1, min(limit, 100)))).all()
        imported_ids = {
            share_id: preset_id
            for share_id, preset_id in session.execute(
                select(SavedStrategy.imported_from_id, SavedStrategy.id).where(
                    SavedStrategy.owner_id == user.id,
                    SavedStrategy.imported_from_id.is_not(None),
                )
            )
        }
        return PlazaListOut(
            items=[
                _public_plaza_item(
                    row, author, user, imported_preset_id=imported_ids.get(row.id)
                )
                for row, author, _ in rows
            ],
            total=rows[0][2] if rows else 0,
        )


def _plaza_share_input(
    body: PlazaShareIn, preset: SavedStrategy | None
) -> SavedStrategyIn:
    if body.strategy is None:
        if preset is None:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "请提供要分享的策略方案。",
                {"field": "strategy"},
            )
        return _stored_strategy_input(preset, overrides=body)
    if not body.name:
        raise ApiError(422, "VALIDATION_ERROR", "请输入策略名称。", {"field": "name"})
    if body.period is None:
        raise ApiError(422, "VALIDATION_ERROR", "请选择K线周期。", {"field": "period"})
    return SavedStrategyIn.model_validate(
        body.model_dump(exclude={"source_preset_id"}, exclude_none=True)
    )


@router.post("/api/strategy-plaza", status_code=201, operation_id="sharePlazaStrategy")
def share_plaza_strategy(body: PlazaShareIn, request: Request) -> PlazaItemOut:
    user = principal(request)
    with session_scope(_factory(request), immediate=True) as session:
        preset = (
            _owned_saved_strategy(session, user.id, body.source_preset_id)
            if body.source_preset_id is not None
            else None
        )
        snapshot = _plaza_share_input(body, preset)
        config, name = _validate_saved_strategy(snapshot)
        now = utcnow()
        row = None
        if preset is not None:
            row = session.scalar(
                select(SharedStrategy).where(
                    SharedStrategy.author_id == user.id,
                    SharedStrategy.source_preset_id == preset.id,
                )
            )
        action = "plaza_update"
        if row is None:
            count = session.scalar(
                select(func.count())
                .select_from(SharedStrategy)
                .where(SharedStrategy.author_id == user.id)
            )
            if int(count or 0) >= 100:
                raise ApiError(429, "QUEUE_FULL", "分享的策略数量已达上限（100 个）。")
            row = SharedStrategy(
                id=new_id(),
                author_id=user.id,
                source_preset_id=body.source_preset_id,
                imports_count=0,
                created_at=now,
            )
            session.add(row)
            action = "plaza_share"
        row.name = name
        row.description = snapshot.description.strip() if snapshot.description else None
        row.strategy_id = config.strategy.id
        row.params_json = json.dumps(
            config.strategy.params.model_dump(mode="json"), ensure_ascii=False
        )
        row.period = snapshot.period
        row.capital = config.capital
        row.fee_bps = config.fee_bps
        row.slippage_bps = config.slippage_bps
        row.updated_at = now
        audit(
            session,
            user.id,
            action,
            row.id,
            {"strategy_id": row.strategy_id, "name": name},
            _client_ip(request),
        )
        imported = _imported_preset(session, user.id, row.id)
        return _public_plaza_item(
            row, user, user, imported_preset_id=imported.id if imported else None
        )


@router.post(
    "/api/strategy-plaza/{share_id}/import",
    status_code=201,
    operation_id="importPlazaStrategy",
)
def import_plaza_strategy(share_id: str, request: Request) -> PlazaImportOut:
    user = principal(request)
    with session_scope(_factory(request), immediate=True) as session:
        result = session.execute(
            select(SharedStrategy, User)
            .join(User, SharedStrategy.author_id == User.id)
            .where(SharedStrategy.id == share_id)
        ).one_or_none()
        if result is None:
            raise ApiError(404, "NOT_FOUND", "找不到该分享策略。")
        share, author = result
        existing = _imported_preset(session, user.id, share.id)
        if existing is not None:
            return PlazaImportOut(
                preset=_public_saved_strategy(
                    existing, shared_id=_preset_share_id(session, existing)
                ),
                item=_public_plaza_item(
                    share, author, user, imported_preset_id=existing.id
                ),
                already_imported=True,
            )
        _check_saved_strategy_quota(session, user.id)
        _validate_saved_strategy(_stored_strategy_input(share))
        now = utcnow()
        created = SavedStrategy(
            id=new_id(),
            owner_id=user.id,
            imported_from_id=share.id,
            name=share.name,
            description=share.description,
            strategy_id=share.strategy_id,
            params_json=share.params_json,
            period=share.period,
            capital=share.capital,
            fee_bps=share.fee_bps,
            slippage_bps=share.slippage_bps,
            created_at=now,
            updated_at=now,
        )
        session.add(created)
        share.imports_count = int(share.imports_count or 0) + 1
        audit(
            session,
            user.id,
            "plaza_import",
            share.id,
            {"preset_id": created.id, "strategy_id": share.strategy_id},
            _client_ip(request),
        )
        return PlazaImportOut(
            preset=_public_saved_strategy(created),
            item=_public_plaza_item(share, author, user, imported_preset_id=created.id),
            already_imported=False,
        )


@router.delete("/api/strategy-plaza/{share_id}", operation_id="deletePlazaStrategy")
def delete_plaza_strategy(share_id: str, request: Request) -> PlazaDeleteOut:
    user = principal(request)
    with session_scope(_factory(request), immediate=True) as session:
        row = session.get(SharedStrategy, share_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "找不到该分享策略。")
        if row.author_id != user.id and user.role != "admin":
            raise ApiError(403, "NOT_ALLOWED", "无权取消他人分享的策略。")
        session.delete(row)
        audit(session, user.id, "plaza_unshare", share_id, None, _client_ip(request))
    return PlazaDeleteOut(deleted=True)


def _quote_online(session: Session) -> bool:
    worker = session.scalar(
        select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
    )
    if worker is None:
        return False
    now = utcnow()
    checks = (
        (worker.futu_status, worker.futu_checked_at),
        (worker.massive_status, worker.massive_checked_at),
        (worker.tiingo_status, worker.tiingo_checked_at),
    )
    return any(
        status == "ok" and checked is not None and now - checked <= FUTU_HEALTH
        for status, checked in checks
    )


def _public_watchlist_item(row: UserSymbol) -> dict[str, object]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "stock_type": row.stock_type,
        "listing_date": row.listing_date,
        "created_at": isoformat(row.created_at),
    }


@router.get("/api/symbols", operation_id="searchSymbols")
def search_symbols(request: Request, q: str = "", limit: int = 20) -> dict[str, object]:
    user = principal(request)
    limit = min(max(limit, 1), 50)
    query = q.strip()
    needle = query.lower()
    bare = needle.removeprefix("us.")
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    with session_scope(_factory(request)) as session:
        owned_rows = session.scalars(
            select(UserSymbol)
            .where(UserSymbol.owner_id == user.id)
            .order_by(UserSymbol.created_at.desc())
        ).all()
        owned_codes = {row.code for row in owned_rows}
        for row in owned_rows:
            if not needle or (
                bare in row.code.lower()
                or needle in row.code.lower()
                or needle in row.name.lower()
            ):
                items.append(
                    {
                        "code": row.code,
                        "name": row.name,
                        "stock_type": row.stock_type,
                        "listing_date": row.listing_date,
                        "imported": True,
                        "source": "watchlist",
                    }
                )
                seen.add(row.code)
        cached_codes = session.scalars(select(CoverageSegment.symbol).distinct()).all()
    for entry in search_catalog(query, limit=limit):
        if entry.code in seen:
            continue
        items.append(
            {
                "code": entry.code,
                "name": entry.name,
                "stock_type": entry.stock_type,
                "listing_date": None,
                "imported": entry.code in owned_codes,
                "source": "catalog",
            }
        )
        seen.add(entry.code)
    for code in cached_codes:
        if code in seen:
            continue
        if not needle or bare in code.lower() or needle in code.lower():
            items.append(
                {
                    "code": code,
                    "name": code,
                    "stock_type": "STOCK",
                    "listing_date": None,
                    "imported": code in owned_codes,
                    "source": "cache",
                }
            )
            seen.add(code)
    normalized = normalize_us_symbol(query)
    if normalized and _SYMBOL.fullmatch(normalized) and normalized not in seen:
        items.insert(
            0,
            {
                "code": normalized,
                "name": normalized,
                "stock_type": "STOCK",
                "listing_date": None,
                "imported": normalized in owned_codes,
                "source": "custom",
            },
        )
    return {"items": items[:limit]}


@router.get("/api/watchlist", operation_id="listWatchlist")
def list_watchlist(request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        rows = session.scalars(
            select(UserSymbol)
            .where(UserSymbol.owner_id == user.id)
            .order_by(UserSymbol.created_at.desc(), UserSymbol.code.asc())
        ).all()
        return {"items": [_public_watchlist_item(row) for row in rows]}


@router.post("/api/watchlist", status_code=201, operation_id="importWatchlist")
def import_watchlist(body: WatchlistImportIn, request: Request) -> dict[str, object]:
    user = principal(request)
    normalized_codes: list[str] = []
    invalid: list[str] = []
    seen_input: set[str] = set()
    for raw in body.symbols:
        code = normalize_us_symbol(raw)
        if not code:
            continue
        if _SYMBOL.fullmatch(code) is None:
            invalid.append(raw.strip())
            continue
        if code not in seen_input:
            seen_input.add(code)
            normalized_codes.append(code)
    if not normalized_codes:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "请输入有效的美股代码，例如 SPY、AAPL 或 US.NVDA。",
            {"field": "symbols"},
        )
    imported: list[str] = []
    skipped: list[str] = []
    with session_scope(_factory(request)) as session:
        existing = {
            row.code
            for row in session.scalars(
                select(UserSymbol).where(UserSymbol.owner_id == user.id)
            ).all()
        }
        futu_ok = _quote_online(session)
        now = utcnow()
        for code in normalized_codes:
            if code in existing:
                skipped.append(code)
                continue
            catalog_entry = CATALOG_BY_CODE.get(code)
            name = catalog_entry.name if catalog_entry else code
            stock_type = catalog_entry.stock_type if catalog_entry else "STOCK"
            listing_date: str | None = None
            if catalog_entry is None and futu_ok:
                try:
                    info = request.app.state.quote_client.symbol(code)
                    name = info.name
                    stock_type = info.stock_type
                    listing_date = info.listing_date
                except DataError:
                    logger.info(
                        "Watchlist import fallback for %s (quote lookup failed)", code
                    )
            session.add(
                UserSymbol(
                    id=new_id(),
                    owner_id=user.id,
                    code=code,
                    name=name,
                    stock_type=stock_type,
                    listing_date=listing_date,
                    created_at=now,
                )
            )
            existing.add(code)
            imported.append(code)
        if imported:
            audit(
                session,
                user.id,
                "watchlist_import",
                None,
                {"codes": imported},
                _client_ip(request),
            )
        rows = session.scalars(
            select(UserSymbol)
            .where(UserSymbol.owner_id == user.id)
            .order_by(UserSymbol.created_at.desc(), UserSymbol.code.asc())
        ).all()
        items = [_public_watchlist_item(row) for row in rows]
    return {
        "imported": imported,
        "skipped": skipped,
        "invalid": invalid,
        "items": items,
    }


@router.delete("/api/watchlist/{code}", operation_id="deleteWatchlistSymbol")
def delete_watchlist_symbol(code: str, request: Request) -> dict[str, bool]:
    user = principal(request)
    normalized = normalize_us_symbol(code)
    with session_scope(_factory(request)) as session:
        row = session.scalar(
            select(UserSymbol).where(
                UserSymbol.owner_id == user.id, UserSymbol.code == normalized
            )
        )
        if row is None:
            raise ApiError(404, "NOT_FOUND", "自选标的不存在。")
        session.delete(row)
        audit(
            session,
            user.id,
            "watchlist_delete",
            normalized,
            None,
            _client_ip(request),
        )
    return {"deleted": True}


@router.get("/api/symbols/{code}", operation_id="getSymbol")
def symbol(code: str, request: Request) -> dict[str, str | None]:
    principal(request)
    if _SYMBOL.fullmatch(code) is None:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "请输入富途美股代码，例如 US.SPY。",
            {"field": "symbol"},
        )
    try:
        info = request.app.state.quote_client.symbol(code)
    except DataError as error:
        status = 403 if error.code == "FUTU_PERMISSION_DENIED" else 503
        raise ApiError(status, error.code, str(error)) from error
    return {
        "code": info.code,
        "name": info.name,
        "stock_type": info.stock_type,
        "listing_date": info.listing_date,
    }


@router.post("/api/uploads", operation_id="createUpload")
async def create_upload(
    request: Request,
    file: Annotated[UploadFile, File()],
    symbol: Annotated[str, Form()],
    timezone: Annotated[str, Form()] = "America/New_York",
    time_semantics: Annotated[Literal["bar_start", "bar_end"], Form()] = "bar_end",
    adjustment: Annotated[Adjustment, Form()] = "unknown",
) -> dict[str, object]:
    user = principal(request)
    settings = _settings(request)
    payload = await file.read()
    with session_scope(_factory(request)) as session:
        count = session.scalar(
            select(func.count())
            .select_from(Upload)
            .where(Upload.owner_id == user.id, Upload.deleted_at.is_(None))
        )
        if int(count or 0) >= settings.max_uploads_per_user:
            raise ApiError(429, "QUEUE_FULL", "上传文件数量已达上限。")
        try:
            imported = parse_csv(
                payload,
                symbol=symbol,
                timezone=timezone,
                time_semantics=time_semantics,
                adjustment=adjustment,
            )
        except DataError as error:
            status = 413 if error.code == "FILE_TOO_LARGE" else 422
            raise ApiError(
                status,
                error.code,
                str(error),
                None if error.row is None else {"row": error.row},
            ) from error
        upload_id = new_id()
        relative = Path("uploads") / user.id / f"{upload_id}.parquet"
        target = settings.data_dir / relative
        write_bars(target, imported.bars)
        period: Period = "5m" if imported.period == "5m" else "1d"
        digest = Snapshot(
            symbol, period, adjustment, "upload", imported.bars, upload_id
        ).content_hash(imported.bars)
        session.add(
            Upload(
                id=upload_id,
                owner_id=user.id,
                filename=file.filename,
                symbol=symbol,
                period=imported.period,
                timezone=timezone,
                time_semantics=time_semantics,
                adjustment=adjustment,
                rows=len(imported.bars),
                first_date=imported.bars[0].trading_date.isoformat(),
                last_date=imported.bars[-1].trading_date.isoformat(),
                data_hash=digest,
                path=relative.as_posix(),
                created_at=utcnow(),
                deleted_at=None,
            )
        )
        audit(
            session,
            user.id,
            "upload",
            upload_id,
            {"rows": len(imported.bars)},
            _client_ip(request),
        )
    return {
        "id": upload_id,
        "symbol": symbol,
        "period": imported.period,
        "rows": len(imported.bars),
        "first_date": imported.bars[0].trading_date.isoformat(),
        "last_date": imported.bars[-1].trading_date.isoformat(),
        "adjustment": adjustment,
    }


@router.get("/api/uploads", operation_id="listUploads")
def list_uploads(request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        rows = session.scalars(
            select(Upload)
            .where(Upload.owner_id == user.id, Upload.deleted_at.is_(None))
            .order_by(Upload.created_at.desc())
        ).all()
        items = [
            {
                "id": row.id,
                "filename": row.filename,
                "symbol": row.symbol,
                "period": row.period,
                "rows": row.rows,
                "first_date": row.first_date,
                "last_date": row.last_date,
                "adjustment": row.adjustment,
                "created_at": isoformat(row.created_at),
            }
            for row in rows
        ]
    return {"items": items, "next_cursor": None}


@router.delete("/api/uploads/{upload_id}", operation_id="deleteUpload")
def delete_upload(upload_id: str, request: Request) -> dict[str, bool]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        upload = _owned_upload(session, user.id, upload_id)
        upload.deleted_at = utcnow()
        audit(session, user.id, "upload_delete", upload_id, None, _client_ip(request))
    return {"deleted": True}


def _validate_job(
    body: JobIn, settings: Settings, session: Session, owner_id: str
) -> tuple[RunConfig, dict[str, object], dict[str, object]]:
    if body.start > body.end:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "开始日期必须早于或等于结束日期。",
            {"field": "start"},
        )
    try:
        config = RunConfig.model_validate(
            {
                "start": body.start,
                "end": body.end,
                "capital": float(body.capital),
                "fee_bps": float(body.fee_bps),
                "slippage_bps": float(body.slippage_bps),
                "label": body.label,
                "strategy": body.strategy,
            }
        )
    except ValidationError as error:
        message = "参数无效。"
        field = "strategy"
        if error.errors():
            message = str(error.errors()[0].get("msg") or message)
            loc = error.errors()[0].get("loc") or ()
            field = ".".join(str(item) for item in loc)
        raise ApiError(422, "VALIDATION_ERROR", message, {"field": field}) from error
    data = body.data
    stored: dict[str, object]
    if data.source == "upload":
        if not data.upload_id:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "请选择上传的行情。",
                {"field": "data.upload_id"},
            )
        upload = _owned_upload(session, owner_id, data.upload_id)
        period = upload.period or "1d"
        stored = {
            "source": "upload",
            "upload_id": upload.id,
            "symbol": upload.symbol,
            "period": period,
            "adjustment": upload.adjustment,
        }
    else:
        if not data.symbol or _SYMBOL.fullmatch(data.symbol) is None:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "请输入富途美股代码，例如 US.SPY。",
                {"field": "symbol"},
            )
        if data.period not in ("1d", "5m"):
            raise ApiError(
                422, "VALIDATION_ERROR", "请选择日线或 5 分钟线。", {"field": "period"}
            )
        period = data.period
        adjustment = data.adjustment or "qfq"
        stored = {
            "source": "futu",
            "symbol": data.symbol,
            "period": period,
            "adjustment": adjustment,
        }
    _validate_strategy_period(config.strategy, period)
    span = (body.end - body.start).days + 1
    limit = settings.max_range_5m_days if period == "5m" else settings.max_range_1d_days
    if span > limit:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            f"{period} 回测区间最多 {limit} 个自然日。",
            {"field": "end"},
        )
    payload = config.model_dump(mode="json")
    payload["data"] = stored
    return config, payload, stored


@router.post("/api/jobs", status_code=202, operation_id="createJob")
def create_job(body: JobIn, request: Request) -> JSONResponse:
    user = principal(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        active = session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.owner_id == user.id,
                Job.deleted_at.is_(None),
                Job.status.in_(("queued", "running")),
            )
        )
        queued = session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status == "queued", Job.deleted_at.is_(None))
        )
        if (
            int(active or 0) >= settings.max_active_jobs_per_user
            or int(queued or 0) >= settings.max_queued_jobs
        ):
            raise ApiError(429, "QUEUE_FULL", "排队任务已达上限。")
        config, payload, data = _validate_job(body, settings, session, user.id)
        job_id = new_id()
        now = utcnow()
        job = Job(
            id=job_id,
            owner_id=user.id,
            status="queued",
            stage=None,
            attempt=0,
            max_attempts=2,
            request_json=body.model_dump_json(),
            config_json=json.dumps(payload, ensure_ascii=False),
            label=config.label,
            strategy=config.strategy.id,
            symbol=str(data.get("symbol") or ""),
            period=str(data.get("period") or ""),
            start_date=config.start.isoformat(),
            end_date=config.end.isoformat(),
            capital=config.capital,
            snapshot_hash=None,
            market_hash=None,
            compare_key=None,
            benchmark_key=None,
            rerun_of=None,
            engine_name=None,
            engine_version=None,
            app_version=settings.app_version,
            error_code=None,
            error_message=None,
            cancel_requested=0,
            worker_id=None,
            heartbeat_at=None,
            created_at=now,
            started_at=None,
            finished_at=None,
            deleted_at=None,
        )
        session.add(job)
        audit(
            session,
            user.id,
            "job_submit",
            job_id,
            {"strategy": config.strategy.id},
            _client_ip(request),
        )
        session.flush()
        position = _queue_position(session, job)
    return JSONResponse(
        {"id": job_id, "status": "queued", "queue_position": position}, status_code=202
    )


@router.get("/api/jobs", operation_id="listJobs")
def list_jobs(
    request: Request,
    status: str | None = None,
    cursor: str | None = None,
    limit: int = 20,
) -> dict[str, object]:
    user = principal(request)
    limit = min(max(limit, 1), 100)
    with session_scope(_factory(request)) as session:
        query = select(Job).where(Job.owner_id == user.id, Job.deleted_at.is_(None))
        if status:
            query = query.where(Job.status == status)
        if cursor:
            created_text, job_id = cursor.split("|", 1)
            created = datetime.fromisoformat(created_text)
            query = query.where(
                or_(
                    Job.created_at < created,
                    and_(Job.created_at == created, Job.id < job_id),
                )
            )
        rows = session.scalars(
            query.order_by(Job.created_at.desc(), Job.id.desc()).limit(limit + 1)
        ).all()
        page = rows[:limit]
        items = []
        for job in page:
            item = _public_job(session, job, detail=True)
            items.append(item)
        next_cursor = None
        if len(rows) > limit and page:
            next_cursor = f"{page[-1].created_at.isoformat()}|{page[-1].id}"
    return {"items": items, "next_cursor": next_cursor}


@router.get("/api/jobs/{job_id}", operation_id="getJob")
def get_job(job_id: str, request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        return _public_job(session, job, detail=True)


@router.post("/api/jobs/{job_id}/cancel", operation_id="cancelJob")
def cancel_job(job_id: str, request: Request) -> dict[str, str]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        if job.status == "queued":
            job.status = "canceled"
            job.finished_at = utcnow()
        elif job.status == "running":
            job.cancel_requested = 1
        else:
            raise ApiError(422, "VALIDATION_ERROR", "任务已结束，不能取消。")
        audit(session, user.id, "job_cancel", job_id, None, _client_ip(request))
        return {"id": job.id, "status": job.status}


@router.post("/api/jobs/{job_id}/rerun", status_code=202, operation_id="rerunJob")
def rerun_job(job_id: str, request: Request) -> JSONResponse:
    user = principal(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        source = _owned_job(session, user.id, job_id)
        active = session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.owner_id == user.id,
                Job.deleted_at.is_(None),
                Job.status.in_(("queued", "running")),
            )
        )
        queued = session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status == "queued", Job.deleted_at.is_(None))
        )
        if (
            int(active or 0) >= settings.max_active_jobs_per_user
            or int(queued or 0) >= settings.max_queued_jobs
        ):
            raise ApiError(429, "QUEUE_FULL", "排队任务已达上限。")
        new_job = new_id()
        now = utcnow()
        job = Job(
            id=new_job,
            owner_id=user.id,
            status="queued",
            stage=None,
            attempt=0,
            max_attempts=2,
            request_json=source.request_json,
            config_json=source.config_json,
            label=source.label,
            strategy=source.strategy,
            symbol=source.symbol,
            period=source.period,
            start_date=source.start_date,
            end_date=source.end_date,
            capital=source.capital,
            snapshot_hash=source.snapshot_hash,
            market_hash=None,
            compare_key=None,
            benchmark_key=None,
            rerun_of=source.id,
            engine_name=None,
            engine_version=None,
            app_version=settings.app_version,
            error_code=None,
            error_message=None,
            cancel_requested=0,
            worker_id=None,
            heartbeat_at=None,
            created_at=now,
            started_at=None,
            finished_at=None,
            deleted_at=None,
        )
        session.add(job)
        audit(
            session,
            user.id,
            "job_submit",
            new_job,
            {"rerun_of": source.id},
            _client_ip(request),
        )
        session.flush()
        position = _queue_position(session, job)
    return JSONResponse(
        {"id": new_job, "status": "queued", "queue_position": position}, status_code=202
    )


@router.delete("/api/jobs/{job_id}", operation_id="deleteJob")
def delete_job(job_id: str, request: Request) -> dict[str, bool]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        if job.status in {"queued", "running"}:
            raise ApiError(409, "JOB_NOT_FINISHED", "请先取消任务再删除。")
        job.deleted_at = utcnow()
        audit(session, user.id, "job_delete", job_id, None, _client_ip(request))
    return {"deleted": True}


def _require_result(session: Session, job: Job) -> ResultRecord:
    if job.status != "succeeded":
        raise ApiError(409, "JOB_NOT_FINISHED", "回测结果尚未就绪。")
    record = session.get(ResultRecord, job.id)
    if record is None:
        raise ApiError(409, "JOB_NOT_FINISHED", "回测结果尚未就绪。")
    return record


@router.get("/api/jobs/{job_id}/summary", operation_id="getJobSummary")
def job_summary(job_id: str, request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        return read_json(Path(record.dir) / "summary.json")


@router.get("/api/jobs/{job_id}/overview", operation_id="getJobOverview")
def job_overview(job_id: str, request: Request) -> list[object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        return read_json(Path(record.dir) / "overview.json")


@router.get("/api/jobs/{job_id}/days/{day}", operation_id="getJobDay")
def job_day(job_id: str, day: str, request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        directory = Path(record.dir)
        summary = read_json(directory / "summary.json")
    granularity = "daily" if summary.get("granularity") == "daily" else "intraday"
    if granularity == "daily":
        raw_days = read_json(directory / "days" / "all.json")
    else:
        path = directory / "days" / f"{day}.json"
        if not path.exists():
            raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
        raw_days = [read_json(path)]
    return _slice_day(raw_days, day, granularity)


@router.get("/api/jobs/{job_id}/chart", operation_id="getJobChart")
def job_chart(job_id: str, request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        directory = Path(record.dir)
        summary = read_json(directory / "summary.json")
        granularity = "daily" if summary.get("granularity") == "daily" else "intraday"
        if granularity == "daily":
            raw_days = read_json(directory / "days" / "all.json")
        else:
            raw_days = _load_result(record)["days"]
    return _build_chart_payload(raw_days, granularity)


_MAX_INTRADAY_CHART_BARS = 5000


def _build_chart_payload(
    days: Sequence[dict[str, Any]], granularity: str
) -> dict[str, object]:
    total_bars = sum(len(item["bars"]) for item in days)
    aggregate = granularity == "intraday" and total_bars > _MAX_INTRADAY_CHART_BARS
    bars: list[dict[str, Any]] = []
    fills: list[dict[str, Any]] = []
    leg_fills: list[dict[str, Any]] = []
    has_leg_events = any("legEvents" in item for item in days)

    for item in days:
        item_bars = item["bars"]
        session_date = item["date"]
        offset = len(bars)
        if aggregate:
            if not item_bars:
                continue
            first = item_bars[0]
            last = item_bars[-1]
            volume_sum = sum(
                float(bar["volume"])
                for bar in item_bars
                if bar.get("volume") is not None
            )
            has_volume = any(bar.get("volume") is not None for bar in item_bars)
            aggregated_bar: dict[str, Any] = {
                "date": session_date,
                "time": last["time"],
                "open": first["open"],
                "high": max(float(bar["high"]) for bar in item_bars),
                "low": min(float(bar["low"]) for bar in item_bars),
                "close": last["close"],
                "position": last["position"],
                "pnlA": last.get("pnlA", 0.0),
                "pnlB": last.get("pnlB", 0.0),
            }
            if has_volume:
                aggregated_bar["volume"] = volume_sum
            bars.append(aggregated_bar)
        else:
            bars.extend({**bar, "date": session_date} for bar in item_bars)
        for key, target in (("events", fills), ("legEvents", leg_fills)):
            target.extend(
                {
                    **event,
                    "date": session_date,
                    "barIndex": offset
                    if aggregate
                    else offset + int(event["barIndex"]),
                }
                for event in item.get(key, ())
                if event["kind"] == "fill"
            )
    payload: dict[str, object] = {
        "resolution": "1d_agg"
        if aggregate
        else ("1d" if granularity == "daily" else "5m"),
        "granularity": "daily" if aggregate else granularity,
        "totalBars": total_bars,
        "bars": bars,
        "fills": fills,
    }
    if has_leg_events:
        payload["legFills"] = leg_fills
    return payload


def _slice_day(
    days: Sequence[dict[str, Any]], selected: str, granularity: str
) -> dict[str, object]:
    if granularity == "intraday":
        day = next((item for item in days if item["date"] == selected), None)
        if day is None:
            raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
        events = list(day["events"])
        bars = list(day["bars"])
        focus = len(bars) - 1 if bars else 0
        for event in events:
            if event["kind"] == "fill":
                focus = int(event["barIndex"])
        payload: dict[str, object] = {
            "date": selected,
            "granularity": "intraday",
            "focusIndex": focus,
            "bars": bars,
            "events": events,
        }
        if "legEvents" in day:
            payload["legEvents"] = day["legEvents"]
        return payload
    index = next(
        (position for position, item in enumerate(days) if item["date"] == selected),
        None,
    )
    if index is None:
        raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
    window = days[max(0, index - 15) : index + 16]
    bars: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    leg_events: list[dict[str, Any]] = []
    focus = 0
    for item in window:
        item_bars = item["bars"]
        offset = len(bars)
        session_date = item["date"]
        if session_date == selected:
            focus = offset
        for key, target in (("events", events), ("legEvents", leg_events)):
            target.extend(
                {**event, "barIndex": offset + int(event["barIndex"])}
                for event in item.get(key, [])
                if session_date == selected or event["kind"] == "fill"
            )
        for bar in item_bars:
            bars.append({**bar, "date": session_date})
    payload = {
        "date": selected,
        "granularity": "daily",
        "focusIndex": focus,
        "bars": bars,
        "events": events,
    }
    if leg_events:
        payload["legEvents"] = leg_events
    return payload


def _load_result(record: ResultRecord) -> dict[str, Any]:
    raw = gzip.decompress((Path(record.dir) / "result.json.gz").read_bytes())
    return json.loads(raw)


@router.get("/api/jobs/{job_id}/export/trades.csv", operation_id="exportTrades")
def export_trades(job_id: str, request: Request) -> Response:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        result = _load_result(record)
        audit(
            session, user.id, "export", job_id, {"kind": "trades"}, _client_ip(request)
        )
    body = trades_csv(result)  # type: ignore[arg-type]
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="backtest-{job_id}-trades.csv"'
        },
    )


@router.get("/api/jobs/{job_id}/export/result.json", operation_id="exportResult")
def export_result(job_id: str, request: Request) -> Response:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        payload = (Path(record.dir) / "result.json.gz").read_bytes()
        audit(
            session, user.id, "export", job_id, {"kind": "result"}, _client_ip(request)
        )
    return Response(
        payload,
        media_type="application/json",
        headers={
            "Content-Encoding": "gzip",
            "Content-Disposition": f'attachment; filename="backtest-{job_id}-result.json"',
        },
    )


@router.get("/api/compare", operation_id="compareJobs")
def compare_jobs(request: Request, a: str, b: str) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        left = _owned_job(session, user.id, a)
        right = _owned_job(session, user.id, b)
        left_record = _require_result(session, left)
        right_record = _require_result(session, right)
        left_summary = read_json(Path(left_record.dir) / "summary.json")
        right_summary = read_json(Path(right_record.dir) / "summary.json")
        left_overview = read_json(Path(left_record.dir) / "overview.json")
        right_overview = read_json(Path(right_record.dir) / "overview.json")
    left_dates = [str(item["date"]) for item in left_overview]
    right_dates = [str(item["date"]) for item in right_overview]
    same = (
        left_summary.get("compareKey") == right_summary.get("compareKey")
        and left_dates == right_dates
    )
    same_benchmark = left_summary.get("benchmarkKey") == right_summary.get(
        "benchmarkKey"
    )
    if not same:
        decision = {
            "overlay": False,
            "delta_overlay": False,
            "reason": "行情版本、区间或初始资金不一致，不能叠加。",
        }
    elif not same_benchmark:
        decision = {
            "overlay": True,
            "delta_overlay": False,
            "reason": "两次回测的基准不同，可切换到累计盈亏或回撤查看叠加",
        }
    else:
        decision = {"overlay": True, "delta_overlay": True, "reason": None}
    return {**decision, "overview": right_overview if decision["overlay"] else []}


def _extract_groups(info: dict[str, Any], token: dict[str, Any]) -> set[str]:
    raw = info.get("groups")
    if raw is None:
        raw = token.get("groups")
    if isinstance(raw, str):
        return {part for part in re.split(r"[\s,]+", raw.strip()) if part}
    if isinstance(raw, list | tuple | set):
        return {str(item).strip() for item in raw if str(item).strip()}
    return set()


def _require_admin(request: Request) -> Principal:
    user = principal(request)
    if user.role != "admin" or user.issuer != _settings(request).oidc_issuer:
        raise ApiError(403, "NOT_ALLOWED", "需要管理员权限。")
    return user


def _admin_futu_response(session: Session, settings: Settings) -> dict[str, object]:
    worker = session.scalar(
        select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
    )
    effective = load_effective_futu_config(session, settings)
    config = public_futu_config(effective, settings)
    if worker is None:
        return {
            "connected": False,
            "used_quota": None,
            "remaining_quota": None,
            "checked_at": None,
            "detail": effective.decrypt_error or "没有 worker 心跳",
            "config": config,
        }
    now = utcnow()
    fresh_ok = bool(
        worker.futu_status == "ok"
        and worker.futu_checked_at is not None
        and now - worker.futu_checked_at <= FUTU_HEALTH
    )
    return {
        "connected": fresh_ok,
        "used_quota": worker.quota_used,
        "remaining_quota": worker.quota_remaining,
        "checked_at": isoformat(worker.futu_checked_at),
        "detail": None if fresh_ok else (worker.futu_detail or "富途行情暂不可用"),
        "config": config,
    }


def _env_private_key_pem(effective: EffectiveFutuConfig) -> str:
    if effective.private_key_pem:
        return effective.private_key_pem
    if effective.private_key_file:
        try:
            return Path(effective.private_key_file).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


@router.get("/api/admin/futu", operation_id="adminFutu")
def admin_futu(request: Request) -> dict[str, object]:
    _require_admin(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        return _admin_futu_response(session, settings)


@router.put("/api/admin/futu/config", operation_id="updateAdminFutuConfig")
def update_admin_futu_config(
    body: AdminFutuConfigIn, request: Request
) -> dict[str, object]:
    user = _require_admin(request)
    settings = _settings(request)
    try:
        api_base = normalize_api_base(body.api_base)
    except DataError as error:
        raise ApiError(422, error.code, str(error), {"field": "api_base"}) from error
    with session_scope(_factory(request)) as session:
        current = load_effective_futu_config(session, settings)
        row = session.get(FutuSetting, 1)
        api_key = (
            body.api_key.strip()
            if body.api_key is not None and body.api_key.strip()
            else current.api_key
        )
        encrypted_key: str | None
        key_updated = False
        if body.clear_private_key:
            encrypted_key = None
            key_updated = True
        elif body.private_key_pem is not None and body.private_key_pem.strip():
            try:
                valid_pem = validate_private_key_pem(
                    body.private_key_pem, body.sign_alg
                )
                encrypted_key = encrypt_private_key(valid_pem, settings)
            except DataError as error:
                raise ApiError(
                    422, error.code, str(error), {"field": "private_key_pem"}
                ) from error
            key_updated = True
        elif row is not None and row.encrypted_private_key:
            try:
                existing_pem = decrypt_private_key(row.encrypted_private_key, settings)
                validate_private_key_pem(existing_pem, body.sign_alg)
            except DataError as error:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    str(error),
                    {"field": "sign_alg"},
                ) from error
            encrypted_key = row.encrypted_private_key
        else:
            carried = _env_private_key_pem(current)
            if carried and can_encrypt_private_key(settings):
                try:
                    valid_pem = validate_private_key_pem(carried, body.sign_alg)
                    encrypted_key = encrypt_private_key(valid_pem, settings)
                except DataError as error:
                    raise ApiError(
                        422,
                        "VALIDATION_ERROR",
                        str(error),
                        {"field": "sign_alg"},
                    ) from error
            else:
                encrypted_key = None

        now = utcnow()
        actor = user.username or user.display_name or user.id
        if row is None:
            row = FutuSetting(
                id=1,
                api_base=api_base,
                api_key=api_key,
                encrypted_private_key=encrypted_key,
                sign_alg=body.sign_alg,
                rate_limit_per_30s=body.rate_limit_per_30s,
                time_key_semantics=body.time_key_semantics,
                version=1,
                updated_by=actor,
                updated_at=now,
            )
            session.add(row)
        else:
            row.api_base = api_base
            row.api_key = api_key
            row.encrypted_private_key = encrypted_key
            row.sign_alg = body.sign_alg
            row.rate_limit_per_30s = body.rate_limit_per_30s
            row.time_key_semantics = body.time_key_semantics
            row.version += 1
            row.updated_by = actor
            row.updated_at = now
        session.flush()
        audit(
            session,
            user.id,
            "futu_config_update",
            "futu_settings",
            {
                "api_base": api_base,
                "sign_alg": body.sign_alg,
                "rate_limit_per_30s": body.rate_limit_per_30s,
                "time_key_semantics": body.time_key_semantics,
                "private_key_updated": key_updated,
                "private_key_cleared": body.clear_private_key,
            },
            _client_ip(request),
        )
        return _admin_futu_response(session, settings)


@router.delete("/api/admin/futu/config", operation_id="resetAdminFutuConfig")
def reset_admin_futu_config(request: Request) -> dict[str, object]:
    user = _require_admin(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        row = session.get(FutuSetting, 1)
        if row is not None:
            session.delete(row)
            session.flush()
            audit(
                session,
                user.id,
                "futu_config_reset",
                "futu_settings",
                None,
                _client_ip(request),
            )
        return _admin_futu_response(session, settings)


@router.post("/api/admin/futu/test", operation_id="testAdminFutuConfig")
def test_admin_futu_config(
    request: Request, body: AdminFutuTestIn | None = None
) -> dict[str, object]:
    _require_admin(request)
    settings = _settings(request)
    draft = body or AdminFutuTestIn()
    with session_scope(_factory(request)) as session:
        current = load_effective_futu_config(session, settings)
    try:
        api_base = (
            normalize_api_base(draft.api_base)
            if draft.api_base is not None and draft.api_base.strip()
            else current.api_base
        )
    except DataError as error:
        raise ApiError(422, error.code, str(error), {"field": "api_base"}) from error
    sign_alg = draft.sign_alg or current.sign_alg
    api_key = (
        draft.api_key.strip()
        if draft.api_key is not None and draft.api_key.strip()
        else current.api_key
    )
    rate_limit = draft.rate_limit_per_30s or current.rate_limit_per_30s
    has_override = any(
        [
            draft.api_base is not None and draft.api_base.strip() != current.api_base,
            draft.api_key is not None and bool(draft.api_key.strip()),
            draft.private_key_pem is not None and bool(draft.private_key_pem.strip()),
            draft.clear_private_key,
            draft.sign_alg is not None and draft.sign_alg != current.sign_alg,
            draft.rate_limit_per_30s is not None
            and draft.rate_limit_per_30s != current.rate_limit_per_30s,
        ]
    )
    if draft.clear_private_key:
        private_key_pem = ""
        private_key_file = ""
    elif draft.private_key_pem is not None and draft.private_key_pem.strip():
        try:
            private_key_pem = validate_private_key_pem(draft.private_key_pem, sign_alg)
        except DataError as error:
            raise ApiError(
                422, error.code, str(error), {"field": "private_key_pem"}
            ) from error
        private_key_file = ""
    else:
        if current.decrypt_error:
            return {
                "ok": False,
                "code": "DATA_SOURCE_UNAVAILABLE",
                "message": current.decrypt_error,
            }
        private_key_pem = current.private_key_pem
        private_key_file = current.private_key_file

    candidate = EffectiveFutuConfig(
        source=current.source,
        version=current.version,
        api_base=api_base,
        api_key=api_key,
        private_key_pem=private_key_pem,
        private_key_file=private_key_file,
        sign_alg=sign_alg,
        rate_limit_per_30s=rate_limit,
        time_key_semantics=current.time_key_semantics,
        has_private_key=bool(private_key_pem or private_key_file),
        private_key_source=current.private_key_source,
        updated_at=current.updated_at,
        updated_by=current.updated_by,
    )
    test_sender = getattr(request.app.state, "futu_test_sender", None)
    client = build_futu_client(
        candidate,
        sender=test_sender,
        sync_clock=False if test_sender is not None else None,
    )
    try:
        quota = client.quota()
    except DataError as error:
        return {"ok": False, "code": error.code, "message": str(error)}
    except Exception:
        logger.warning("Admin Futu connection test failed", exc_info=True)
        return {
            "ok": False,
            "code": "DATA_SOURCE_UNAVAILABLE",
            "message": "富途行情连接测试失败。",
        }
    finally:
        client.close()

    if not has_override:
        with session_scope(_factory(request)) as session:
            worker = session.scalar(
                select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
            )
            if worker is not None:
                worker.futu_status = "ok"
                worker.futu_detail = None
                worker.futu_checked_at = utcnow()
                worker.quota_used = quota.used
                worker.quota_remaining = quota.remaining
    return {
        "ok": True,
        "used_quota": quota.used,
        "remaining_quota": quota.remaining,
        "message": f"连接成功，历史 K 线额度已用 {quota.used} / 剩余 {quota.remaining}。",
    }


def _quote_health(worker: Worker, now: datetime) -> tuple[str, str | None]:
    legacy = worker.massive_status is None and worker.tiingo_status is None
    if legacy:
        if (
            worker.futu_status == "ok"
            and worker.futu_checked_at
            and now - worker.futu_checked_at <= FUTU_HEALTH
        ):
            return "ok", None
        if worker.futu_checked_at is None:
            return "down", worker.futu_detail or "尚未检查富途行情"
        return "down", worker.futu_detail or "富途行情暂不可用"
    online: list[str] = []
    problems: list[str] = []
    for label, key in (("富途", "futu"), ("Massive", "massive"), ("Tiingo", "tiingo")):
        status = getattr(worker, f"{key}_status")
        checked = getattr(worker, f"{key}_checked_at")
        detail = getattr(worker, f"{key}_detail")
        fresh = status == "ok" and checked is not None and now - checked <= FUTU_HEALTH
        if fresh:
            online.append(label)
        elif status in (None, "off"):
            continue
        else:
            text = detail if isinstance(detail, str) and detail else "暂不可用"
            problems.append(f"{label}：{text}")
    if online:
        return "ok", "、".join(online) + " 在线"
    return "down", "；".join(problems) or worker.futu_detail or "行情暂不可用"


def _source_connection(worker: Worker | None, name: str) -> dict[str, object]:
    if worker is None:
        return {
            "connected": False,
            "status": "unknown",
            "checked_at": None,
            "detail": "没有 worker 心跳",
        }
    status = getattr(worker, f"{name}_status")
    checked = getattr(worker, f"{name}_checked_at")
    detail = getattr(worker, f"{name}_detail")
    now = utcnow()
    fresh = status == "ok" and checked is not None and now - checked <= FUTU_HEALTH
    return {
        "connected": fresh,
        "status": status or "unknown",
        "checked_at": isoformat(checked) if isinstance(checked, datetime) else None,
        "detail": None if fresh else (detail if isinstance(detail, str) else None),
    }


def _sources_payload(session: Session, settings: Settings) -> dict[str, object]:
    worker = session.scalar(
        select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
    )
    policy = load_quote_policy(session, settings)
    massive = load_massive_config(session, settings)
    tiingo = load_tiingo_config(session, settings)
    public = public_policy(policy)
    return {
        "priority": public["priority"],
        "enabled": public["enabled"],
        "policy_source": policy.source,
        "updated_at": public["updated_at"],
        "updated_by": public["updated_by"],
        "connections": {
            "futu": _source_connection(worker, "futu"),
            "massive": _source_connection(worker, "massive"),
            "tiingo": _source_connection(worker, "tiingo"),
        },
        "massive": public_token_config(massive),
        "tiingo": public_token_config(tiingo),
    }


def _save_token_row(
    session: Session,
    *,
    row: MassiveSetting | TiingoSetting | None,
    name: Literal["massive", "tiingo"],
    api_base: str,
    api_key: str,
    rate_limit: int,
    actor: str,
    now: datetime,
) -> None:
    if row is None:
        if name == "massive":
            session.add(
                MassiveSetting(
                    id=1,
                    api_base=api_base,
                    api_key=api_key,
                    rate_limit_per_minute=rate_limit,
                    version=1,
                    updated_by=actor,
                    updated_at=now,
                )
            )
        else:
            session.add(
                TiingoSetting(
                    id=1,
                    api_base=api_base,
                    api_token=api_key,
                    rate_limit_per_hour=rate_limit,
                    version=1,
                    updated_by=actor,
                    updated_at=now,
                )
            )
        return
    row.api_base = api_base
    row.version += 1
    row.updated_by = actor
    row.updated_at = now
    if isinstance(row, MassiveSetting):
        row.api_key = api_key
        row.rate_limit_per_minute = rate_limit
    else:
        row.api_token = api_key
        row.rate_limit_per_hour = rate_limit


@router.get("/api/admin/sources", operation_id="adminSources")
def admin_sources(request: Request) -> dict[str, object]:
    _require_admin(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        return _sources_payload(session, settings)


@router.put("/api/admin/sources/policy", operation_id="updateAdminQuotePolicy")
def update_admin_quote_policy(
    body: AdminQuotePolicyIn, request: Request
) -> dict[str, object]:
    user = _require_admin(request)
    settings = _settings(request)
    if set(body.priority) != {"futu", "massive", "tiingo"}:
        raise ApiError(
            422, "VALIDATION_ERROR", "行情源顺序必须包含富途、Massive 和 Tiingo。"
        )
    missing = [
        name for name in ("futu", "massive", "tiingo") if name not in body.enabled
    ]
    if missing:
        raise ApiError(422, "VALIDATION_ERROR", "请为每个行情源设置是否参与复合。")
    with session_scope(_factory(request)) as session:
        row = session.get(QuotePolicy, 1)
        now = utcnow()
        actor = user.username or user.display_name or user.id
        priority = ",".join(body.priority)
        if row is None:
            row = QuotePolicy(
                id=1,
                priority=priority,
                futu_enabled=int(body.enabled["futu"]),
                massive_enabled=int(body.enabled["massive"]),
                tiingo_enabled=int(body.enabled["tiingo"]),
                version=1,
                updated_by=actor,
                updated_at=now,
            )
            session.add(row)
        else:
            row.priority = priority
            row.futu_enabled = int(body.enabled["futu"])
            row.massive_enabled = int(body.enabled["massive"])
            row.tiingo_enabled = int(body.enabled["tiingo"])
            row.version += 1
            row.updated_by = actor
            row.updated_at = now
        session.flush()
        audit(
            session,
            user.id,
            "quote_policy_update",
            "quote_policy",
            {"priority": body.priority, "enabled": body.enabled},
            _client_ip(request),
        )
        return _sources_payload(session, settings)


@router.put("/api/admin/sources/massive", operation_id="updateAdminMassiveConfig")
def update_admin_massive_config(
    body: AdminMassiveConfigIn, request: Request
) -> dict[str, object]:
    return _update_token_source(
        request,
        "massive",
        body.api_base,
        body.api_key,
        body.clear_api_key,
        body.rate_limit_per_minute,
    )


@router.delete("/api/admin/sources/massive", operation_id="resetAdminMassiveConfig")
def reset_admin_massive_config(request: Request) -> dict[str, object]:
    return _reset_token_source(request, "massive")


@router.post("/api/admin/sources/massive/test", operation_id="testAdminMassiveConfig")
def test_admin_massive_config(
    request: Request, body: AdminTokenTestIn | None = None
) -> dict[str, object]:
    return _test_token_source(request, "massive", body or AdminTokenTestIn())


@router.put("/api/admin/sources/tiingo", operation_id="updateAdminTiingoConfig")
def update_admin_tiingo_config(
    body: AdminTiingoConfigIn, request: Request
) -> dict[str, object]:
    return _update_token_source(
        request,
        "tiingo",
        body.api_base,
        body.api_key,
        body.clear_api_key,
        body.rate_limit_per_hour,
    )


@router.delete("/api/admin/sources/tiingo", operation_id="resetAdminTiingoConfig")
def reset_admin_tiingo_config(request: Request) -> dict[str, object]:
    return _reset_token_source(request, "tiingo")


@router.post("/api/admin/sources/tiingo/test", operation_id="testAdminTiingoConfig")
def test_admin_tiingo_config(
    request: Request, body: AdminTokenTestIn | None = None
) -> dict[str, object]:
    return _test_token_source(request, "tiingo", body or AdminTokenTestIn())


def _update_token_source(
    request: Request,
    name: Literal["massive", "tiingo"],
    api_base_raw: str,
    api_key: str | None,
    clear_api_key: bool,
    rate_limit: int,
) -> dict[str, object]:
    user = _require_admin(request)
    settings = _settings(request)
    try:
        api_base = normalize_api_base(api_base_raw)
    except DataError as error:
        raise ApiError(422, error.code, str(error), {"field": "api_base"}) from error
    with session_scope(_factory(request)) as session:
        current = (
            load_massive_config(session, settings)
            if name == "massive"
            else load_tiingo_config(session, settings)
        )
        if clear_api_key:
            key = ""
        elif api_key is not None and api_key.strip():
            key = api_key.strip()
        else:
            key = current.api_key
        row = session.get(MassiveSetting if name == "massive" else TiingoSetting, 1)
        actor = user.username or user.display_name or user.id
        _save_token_row(
            session,
            row=row,
            name=name,
            api_base=api_base,
            api_key=key,
            rate_limit=rate_limit,
            actor=actor,
            now=utcnow(),
        )
        session.flush()
        audit(
            session,
            user.id,
            f"{name}_config_update",
            f"{name}_settings",
            {
                "api_base": api_base,
                "rate_limit": rate_limit,
                "key_cleared": clear_api_key,
            },
            _client_ip(request),
        )
        return _sources_payload(session, settings)


def _reset_token_source(
    request: Request, name: Literal["massive", "tiingo"]
) -> dict[str, object]:
    user = _require_admin(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        row = session.get(MassiveSetting if name == "massive" else TiingoSetting, 1)
        if row is not None:
            session.delete(row)
            session.flush()
            audit(
                session,
                user.id,
                f"{name}_config_reset",
                f"{name}_settings",
                None,
                _client_ip(request),
            )
        return _sources_payload(session, settings)


def _test_token_source(
    request: Request, name: Literal["massive", "tiingo"], draft: AdminTokenTestIn
) -> dict[str, object]:
    _require_admin(request)
    settings = _settings(request)
    with session_scope(_factory(request)) as session:
        current = (
            load_massive_config(session, settings)
            if name == "massive"
            else load_tiingo_config(session, settings)
        )
    try:
        api_base = (
            normalize_api_base(draft.api_base)
            if draft.api_base is not None and draft.api_base.strip()
            else current.api_base
        )
    except DataError as error:
        raise ApiError(422, error.code, str(error), {"field": "api_base"}) from error
    if draft.clear_api_key:
        api_key = ""
    elif draft.api_key is not None and draft.api_key.strip():
        api_key = draft.api_key.strip()
    else:
        api_key = current.api_key
    rate_limit = draft.rate_limit or current.rate_limit
    sender = getattr(request.app.state, f"{name}_test_sender", None)
    if name == "massive":
        client = MassiveQuoteClient(
            api_base=api_base,
            api_key=api_key,
            rate_limit_per_minute=rate_limit,
            sender=sender,
        )
        label = "Massive"
    else:
        client = TiingoQuoteClient(
            api_base=api_base,
            api_token=api_key,
            rate_limit_per_hour=rate_limit,
            sender=sender,
        )
        label = "Tiingo"
    try:
        client.quota()
    except DataError as error:
        return {"ok": False, "code": error.code, "message": str(error)}
    except Exception:
        logger.warning("%s connection test failed", label, exc_info=True)
        return {
            "ok": False,
            "code": "DATA_SOURCE_UNAVAILABLE",
            "message": f"{label} 连接测试失败。",
        }
    finally:
        client.close()
    return {"ok": True, "message": f"{label} 连接成功。"}


def health_payload(request: Request) -> tuple[int, dict[str, object]]:
    database = "ok"
    worker_status = "down"
    worker_detail = "没有 worker 心跳"
    futu_status = "down"
    futu_detail: str | None = "尚未检查富途行情"
    try:
        with session_scope(_factory(request)) as session:
            session.scalar(select(func.count()).select_from(User))
            worker = session.scalar(
                select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
            )
            if worker is not None:
                now = utcnow()
                if now - worker.heartbeat_at <= WORKER_HEALTH:
                    worker_status = "ok"
                    worker_detail = None
                else:
                    worker_detail = "worker 心跳超时"
                futu_status, futu_detail = _quote_health(worker, now)
    except Exception:
        logger.warning("Health check database query failed", exc_info=True)
        database = "down"
    status = "ok" if database == "ok" else "degraded"
    body = {
        "status": status,
        "database": {
            "status": database,
            "detail": None if database == "ok" else "数据库不可用",
        },
        "worker": {"status": worker_status, "detail": worker_detail},
        "futu": {"status": futu_status, "detail": futu_detail},
    }
    return (200 if database == "ok" else 503), body
