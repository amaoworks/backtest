import gzip
import hashlib
import json
import logging
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
    IDLE_SESSION,
    WORKER_HEALTH,
    isoformat,
    utcnow,
)
from backtest.config import Settings
from backtest.data.csv_import import parse_csv
from backtest.data.errors import DataError
from backtest.data.parquet_io import write_bars
from backtest.data.snapshot import Adjustment, Snapshot
from backtest.data.symbols import CATALOG_BY_CODE, normalize_us_symbol, search_catalog
from backtest.db.models import (
    AuditLog,
    CoverageSegment,
    Job,
    ResultRecord,
    SavedStrategy,
    Upload,
    User,
    UserSymbol,
    Worker,
)
from backtest.db.models import Session as SessionRow
from backtest.db.session import session_scope
from backtest.ids import new_id
from backtest.results.export import read_json, trades_csv
from backtest.strategies.catalog import strategy_catalog
from backtest.strategies.schemas import IntradayT, Period, RunConfig

from .errors import ApiError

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
    strategy: dict[str, object]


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
    strategy: dict[str, object]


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
                created_at=now,
                last_login_at=now,
            )
            session.add(user)
            session.flush()
        else:
            user.username = username or user.username
            user.display_name = name
            user.email = str(email) if email else user.email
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


@router.get("/api/strategies", operation_id="listStrategies")
def strategies(request: Request) -> list[dict[str, object]]:
    principal(request)
    return strategy_catalog()


def _public_saved_strategy(row: SavedStrategy) -> dict[str, object]:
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
        message = "策略参数无效。"
        field = "strategy"
        if error.errors():
            message = str(error.errors()[0].get("msg") or message)
            loc = error.errors()[0].get("loc") or ()
            field = ".".join(str(item) for item in loc)
        raise ApiError(422, "VALIDATION_ERROR", message, {"field": field}) from error
    if isinstance(config.strategy, IntradayT) and body.period != "5m":
        raise ApiError(
            422, "VALIDATION_ERROR", "日内做 T 需要 5 分钟行情。", {"field": "period"}
        )
    return config, name


@router.get("/api/saved-strategies", operation_id="listSavedStrategies")
def list_saved_strategies(request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        rows = session.scalars(
            select(SavedStrategy)
            .where(SavedStrategy.owner_id == user.id)
            .order_by(SavedStrategy.updated_at.desc(), SavedStrategy.id.desc())
        ).all()
        return {"items": [_public_saved_strategy(row) for row in rows]}


@router.post(
    "/api/saved-strategies", status_code=201, operation_id="createSavedStrategy"
)
def create_saved_strategy(body: SavedStrategyIn, request: Request) -> dict[str, object]:
    user = principal(request)
    config, name = _validate_saved_strategy(body)
    now = utcnow()
    preset_id = new_id()
    params_dump = config.strategy.params.model_dump(mode="json")
    with session_scope(_factory(request)) as session:
        count = session.scalar(
            select(func.count())
            .select_from(SavedStrategy)
            .where(SavedStrategy.owner_id == user.id)
        )
        if int(count or 0) >= 100:
            raise ApiError(429, "QUEUE_FULL", "保存的策略数量已达上限（100 个）。")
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
) -> dict[str, object]:
    user = principal(request)
    config, name = _validate_saved_strategy(body)
    params_dump = config.strategy.params.model_dump(mode="json")
    with session_scope(_factory(request)) as session:
        row = session.get(SavedStrategy, preset_id)
        if row is None or row.owner_id != user.id:
            raise ApiError(404, "NOT_FOUND", "找不到该已保存策略。")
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
        return _public_saved_strategy(row)


@router.delete("/api/saved-strategies/{preset_id}", operation_id="deleteSavedStrategy")
def delete_saved_strategy(preset_id: str, request: Request) -> dict[str, bool]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        row = session.get(SavedStrategy, preset_id)
        if row is None or row.owner_id != user.id:
            raise ApiError(404, "NOT_FOUND", "找不到该已保存策略。")
        session.delete(row)
        audit(session, user.id, "strategy_delete", preset_id, None, _client_ip(request))
    return {"deleted": True}


def _opend_online(session: Session) -> bool:
    worker = session.scalar(
        select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
    )
    return bool(
        worker is not None
        and worker.opend_status == "ok"
        and worker.opend_checked_at is not None
        and utcnow() - worker.opend_checked_at <= timedelta(seconds=60)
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
        opend_ok = _opend_online(session)
        now = utcnow()
        for code in normalized_codes:
            if code in existing:
                skipped.append(code)
                continue
            catalog_entry = CATALOG_BY_CODE.get(code)
            name = catalog_entry.name if catalog_entry else code
            stock_type = catalog_entry.stock_type if catalog_entry else "STOCK"
            listing_date: str | None = None
            if catalog_entry is None and opend_ok:
                try:
                    info = request.app.state.quote_client.symbol(code)
                    name = info.name
                    stock_type = info.stock_type
                    listing_date = info.listing_date
                except DataError:
                    logger.info(
                        "Watchlist import fallback for %s (OpenD lookup failed)", code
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
    if isinstance(config.strategy, IntradayT) and period != "5m":
        raise ApiError(
            422, "VALIDATION_ERROR", "日内做 T 需要 5 分钟行情。", {"field": "period"}
        )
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
        return {
            "date": selected,
            "granularity": "intraday",
            "focusIndex": focus,
            "bars": bars,
            "events": events,
        }
    index = next(
        (position for position, item in enumerate(days) if item["date"] == selected),
        None,
    )
    if index is None:
        raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
    window = days[max(0, index - 15) : index + 16]
    bars: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    focus = 0
    for item in window:
        item_bars = item["bars"]
        item_events = item["events"]
        offset = len(bars)
        session_date = item["date"]
        chosen = (
            item_events
            if session_date == selected
            else [event for event in item_events if event["kind"] == "fill"]
        )
        if session_date == selected:
            focus = offset
        for event in chosen:
            events.append({**event, "barIndex": offset + int(event["barIndex"])})
        for bar in item_bars:
            bars.append({**bar, "date": session_date})
    return {
        "date": selected,
        "granularity": "daily",
        "focusIndex": focus,
        "bars": bars,
        "events": events,
    }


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


@router.get("/api/admin/futu", operation_id="adminFutu")
def admin_futu(request: Request) -> dict[str, object]:
    user = principal(request)
    if user.role != "admin" or user.issuer != _settings(request).oidc_issuer:
        raise ApiError(403, "NOT_ALLOWED", "需要管理员权限。")
    with session_scope(_factory(request)) as session:
        worker = session.scalar(
            select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
        )
        if worker is None:
            return {"connected": False, "used_quota": None, "remaining_quota": None}
        return {
            "connected": worker.opend_status == "ok",
            "used_quota": worker.quota_used,
            "remaining_quota": worker.quota_remaining,
            "checked_at": isoformat(worker.opend_checked_at),
        }


def health_payload(request: Request) -> tuple[int, dict[str, object]]:
    database = "ok"
    worker_status = "down"
    worker_detail = "没有 worker 心跳"
    opend_status = "down"
    opend_detail = "尚未检查富途行情"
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
                if (
                    worker.opend_status == "ok"
                    and worker.opend_checked_at
                    and now - worker.opend_checked_at <= timedelta(seconds=60)
                ):
                    opend_status = "ok"
                    opend_detail = None
                elif worker.opend_status:
                    opend_detail = "富途行情暂不可用"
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
        "opend": {"status": opend_status, "detail": opend_detail},
    }
    return (200 if database == "ok" else 503), body
