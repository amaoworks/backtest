import gzip
import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from backtest.auth.allowlist import load_allowlist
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
from backtest.db.models import AuditLog, Job, ResultRecord, Upload, User, Worker
from backtest.db.session import session_scope
from backtest.ids import new_id
from backtest.results.export import read_json, trades_csv
from backtest.strategies.catalog import strategy_catalog
from backtest.strategies.schemas import IntradayT, Period, RunConfig

from .errors import ApiError

router = APIRouter()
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
        row = session.get(_session_model(), digest)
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


def _session_model() -> type:
    from backtest.db.models import Session as SessionRow

    return SessionRow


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


def _job_summary(summary: object) -> dict[str, object] | None:
    if isinstance(summary, dict) and isinstance(summary.get("summary"), dict):
        return summary["summary"]
    return None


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
    summary_doc = None
    if job.status == "succeeded":
        record = session.get(ResultRecord, job.id)
        if record is not None:
            summary_doc = json.loads(record.summary_json)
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
        "summary": _job_summary(summary_doc),
        "compare_key": job.compare_key,
        "benchmark_key": job.benchmark_key,
    }
    if detail:
        body["config"] = json.loads(job.config_json)
        dates: list[str] = []
        record = session.get(ResultRecord, job.id)
        overview_path = None if record is None else Path(record.dir) / "overview.json"
        if overview_path is not None and overview_path.exists():
            raw = read_json(overview_path)
            if isinstance(raw, list):
                dates = [
                    str(item["date"])
                    for item in raw
                    if isinstance(item, dict) and "date" in item
                ]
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
    sub = str(info.get("sub") or "")
    username = str(info.get("preferred_username") or "")
    name = str(info.get("name") or username or sub)
    email = info.get("email")
    groups = info.get("groups") or []
    if isinstance(groups, str):
        groups = groups.split()
    group_list = [str(item) for item in groups]
    allow = load_allowlist(settings.allowlist_file)
    if not allow.allows(settings.oidc_issuer, sub, group_list):
        with session_scope(_factory(request)) as session:
            audit(
                session,
                None,
                "login_denied",
                sub,
                {"username": username},
                _client_ip(request),
            )
        page = (
            "<!doctype html><meta charset='utf-8'><title>无权访问</title>"
            f"<h1>无权访问回测工作台</h1><p>sub：{sub}</p><p>用户名：{username or name}</p>"
        )
        return HTMLResponse(page, status_code=403)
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
                role="admin" if allow.is_admin(sub) else "user",
                created_at=now,
                last_login_at=now,
            )
            session.add(user)
            session.flush()
        else:
            user.username = username or user.username
            user.display_name = name
            user.email = str(email) if email else user.email
            user.role = "admin" if allow.is_admin(sub) else "user"
            user.last_login_at = now
        user_id = user.id
        raw = secrets.token_urlsafe(32)
        session.add(
            _session_model()(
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
        row = session.get(_session_model(), digest)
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
) -> tuple[RunConfig, dict[str, object]]:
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
        if adjustment not in ("qfq", "none"):
            raise ApiError(
                422, "VALIDATION_ERROR", "复权口径无效。", {"field": "adjustment"}
            )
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
    return config, payload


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
        config, payload = _validate_job(body, settings, session, user.id)
        job_id = new_id()
        now = utcnow()
        raw_data = payload["data"]
        data = raw_data if isinstance(raw_data, dict) else {}
        session.add(
            Job(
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
        )
        audit(
            session,
            user.id,
            "job_submit",
            job_id,
            {"strategy": config.strategy.id},
            _client_ip(request),
        )
        session.flush()
        stored = session.get(Job, job_id)
        position = 1 if stored is None else _queue_position(session, stored)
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
        session.add(
            Job(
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
        )
        audit(
            session,
            user.id,
            "job_submit",
            new_job,
            {"rerun_of": source.id},
            _client_ip(request),
        )
        session.flush()
        stored = session.get(Job, new_job)
        position = 1 if stored is None else _queue_position(session, stored)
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
        payload = read_json(Path(record.dir) / "summary.json")
    if not isinstance(payload, dict):
        raise ApiError(500, "INTERNAL", "结果摘要无效。")
    return payload


@router.get("/api/jobs/{job_id}/overview", operation_id="getJobOverview")
def job_overview(job_id: str, request: Request) -> list[object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        payload = read_json(Path(record.dir) / "overview.json")
    if not isinstance(payload, list):
        raise ApiError(500, "INTERNAL", "逐日结果无效。")
    return payload


@router.get("/api/jobs/{job_id}/days/{day}", operation_id="getJobDay")
def job_day(job_id: str, day: str, request: Request) -> dict[str, object]:
    user = principal(request)
    with session_scope(_factory(request)) as session:
        job = _owned_job(session, user.id, job_id)
        record = _require_result(session, job)
        directory = Path(record.dir)
        summary = read_json(directory / "summary.json")
    granularity = "intraday"
    if isinstance(summary, dict) and summary.get("granularity") == "daily":
        granularity = "daily"
    if granularity == "daily":
        raw_days = read_json(directory / "days" / "all.json")
    else:
        path = directory / "days" / f"{day}.json"
        if not path.exists():
            raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
        one = read_json(path)
        raw_days = [one]
    if not isinstance(raw_days, list):
        raise ApiError(500, "INTERNAL", "K 线结果无效。")
    return _slice_day(raw_days, day, granularity)


def _slice_day(
    days: list[object], selected: str, granularity: str
) -> dict[str, object]:
    parsed = [day for day in days if isinstance(day, dict)]
    if granularity == "intraday":
        day = next((item for item in parsed if item.get("date") == selected), None)
        if day is None:
            raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
        events = _list(day.get("events"))
        bars = _list(day.get("bars"))
        focus = len(bars) - 1 if bars else 0
        for event in events:
            if isinstance(event, dict) and event.get("kind") == "fill":
                focus = int(event.get("barIndex") or 0)
        return {
            "date": selected,
            "granularity": "intraday",
            "focusIndex": focus,
            "bars": bars,
            "events": events,
        }
    index = next(
        (
            position
            for position, item in enumerate(parsed)
            if item.get("date") == selected
        ),
        None,
    )
    if index is None:
        raise ApiError(404, "NOT_FOUND", "找不到该交易日。")
    window = parsed[max(0, index - 15) : index + 16]
    bars: list[object] = []
    events: list[object] = []
    focus = 0
    for item in window:
        item_bars = _list(item.get("bars"))
        item_events = _list(item.get("events"))
        offset = len(bars)
        chosen = (
            item_events
            if item.get("date") == selected
            else [
                event
                for event in item_events
                if isinstance(event, dict) and event.get("kind") == "fill"
            ]
        )
        if item.get("date") == selected:
            focus = offset
        for event in chosen:
            if isinstance(event, dict):
                moved = dict(event)
                moved["barIndex"] = offset + int(event.get("barIndex") or 0)
                events.append(moved)
        session_date = item.get("date")
        for bar in item_bars:
            if isinstance(bar, dict):
                copied = dict(bar)
                copied["date"] = session_date
                bars.append(copied)
            else:
                bars.append(bar)
    return {
        "date": selected,
        "granularity": "daily",
        "focusIndex": focus,
        "bars": bars,
        "events": events,
    }


def _load_result(record: ResultRecord) -> dict[str, object]:
    raw = gzip.decompress((Path(record.dir) / "result.json.gz").read_bytes())
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ApiError(500, "INTERNAL", "结果文件无效。")
    return payload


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
    if not isinstance(left_summary, dict) or not isinstance(right_summary, dict):
        raise ApiError(500, "INTERNAL", "结果摘要无效。")
    left_dates = _dates(left_overview)
    right_dates = _dates(right_overview)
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


def _list(value: object) -> list[object]:
    if isinstance(value, list):
        return [item for item in value]
    return []


def _dates(overview: object) -> list[str]:
    if not isinstance(overview, list):
        return []
    return [
        str(item["date"])
        for item in overview
        if isinstance(item, dict) and "date" in item
    ]


@router.get("/api/admin/futu", operation_id="adminFutu")
def admin_futu(request: Request) -> dict[str, object]:
    user = principal(request)
    allow = load_allowlist(_settings(request).allowlist_file)
    if not allow.is_admin(user.sub):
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
    try:
        with session_scope(_factory(request)) as session:
            session.scalar(select(func.count()).select_from(User))
    except Exception:
        database = "down"
    worker_status = "down"
    worker_detail = "没有 worker 心跳"
    opend_status = "down"
    opend_detail = "尚未检查富途行情"
    try:
        with session_scope(_factory(request)) as session:
            worker = session.scalar(
                select(Worker).order_by(Worker.heartbeat_at.desc()).limit(1)
            )
            if worker is not None:
                age = utcnow() - worker.heartbeat_at
                if age <= WORKER_HEALTH:
                    worker_status = "ok"
                    worker_detail = None
                else:
                    worker_detail = "worker 心跳超时"
                if (
                    worker.opend_status == "ok"
                    and worker.opend_checked_at
                    and utcnow() - worker.opend_checked_at <= timedelta(seconds=60)
                ):
                    opend_status = "ok"
                    opend_detail = None
                elif worker.opend_status:
                    opend_detail = "富途行情暂不可用"
    except Exception:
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
