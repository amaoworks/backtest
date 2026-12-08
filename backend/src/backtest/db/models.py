from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backtest.db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("issuer", "sub"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    issuer: Mapped[str]
    sub: Mapped[str]
    username: Mapped[str | None]
    email: Mapped[str | None]
    display_name: Mapped[str | None]
    role: Mapped[str] = mapped_column(default="user")
    created_at: Mapped[datetime]
    last_login_at: Mapped[datetime | None]


class Session(Base):
    __tablename__ = "sessions"

    id_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    id_token: Mapped[str | None]
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    user_agent: Mapped[str | None]
    ip: Mapped[str | None]


class Upload(Base):
    __tablename__ = "uploads"

    id: Mapped[str] = mapped_column(primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str | None]
    symbol: Mapped[str | None]
    period: Mapped[str | None]
    timezone: Mapped[str | None]
    time_semantics: Mapped[str | None]
    adjustment: Mapped[str | None]
    rows: Mapped[int | None]
    first_date: Mapped[str | None]
    last_date: Mapped[str | None]
    data_hash: Mapped[str | None]
    path: Mapped[str | None]
    created_at: Mapped[datetime]
    deleted_at: Mapped[datetime | None]


class CoverageSegment(Base):
    __tablename__ = "coverage_segments"

    namespace: Mapped[str] = mapped_column(primary_key=True, server_default="futu")
    symbol: Mapped[str] = mapped_column(primary_key=True)
    period: Mapped[str] = mapped_column(primary_key=True)
    adjustment: Mapped[str] = mapped_column(primary_key=True)
    generation: Mapped[int] = mapped_column(primary_key=True)
    start_date: Mapped[date] = mapped_column(primary_key=True)
    end_date: Mapped[date]
    fetched_at: Mapped[datetime]


class SnapshotRecord(Base):
    __tablename__ = "snapshots"

    hash: Mapped[str] = mapped_column(primary_key=True)
    source: Mapped[str]
    symbol: Mapped[str | None]
    period: Mapped[str | None]
    adjustment: Mapped[str | None]
    first_ts: Mapped[int | None]
    last_ts: Mapped[int | None]
    rows: Mapped[int | None]
    path: Mapped[str]
    created_at: Mapped[datetime]


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("jobs_owner_created", "owner_id", "created_at"),
        Index("jobs_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str]
    stage: Mapped[str | None]
    attempt: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=2)
    request_json: Mapped[str] = mapped_column(Text)
    config_json: Mapped[str] = mapped_column(Text)
    label: Mapped[str | None]
    strategy: Mapped[str | None]
    symbol: Mapped[str | None]
    period: Mapped[str | None]
    start_date: Mapped[str | None]
    end_date: Mapped[str | None]
    capital: Mapped[float | None]
    snapshot_hash: Mapped[str | None]
    market_hash: Mapped[str | None]
    compare_key: Mapped[str | None]
    benchmark_key: Mapped[str | None]
    rerun_of: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"))
    engine_name: Mapped[str | None]
    engine_version: Mapped[str | None]
    app_version: Mapped[str | None]
    error_code: Mapped[str | None]
    error_message: Mapped[str | None]
    cancel_requested: Mapped[int] = mapped_column(default=0)
    worker_id: Mapped[str | None]
    heartbeat_at: Mapped[datetime | None]
    created_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]


class ResultRecord(Base):
    __tablename__ = "results"

    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), primary_key=True)
    summary_json: Mapped[str] = mapped_column(Text)
    dir: Mapped[str]
    size_bytes: Mapped[int | None]
    created_at: Mapped[datetime]


class Worker(Base):
    __tablename__ = "workers"

    id: Mapped[str] = mapped_column(primary_key=True)
    started_at: Mapped[datetime]
    heartbeat_at: Mapped[datetime]
    version: Mapped[str | None]
    futu_status: Mapped[str | None]
    futu_detail: Mapped[str | None] = mapped_column(default=None)
    quota_used: Mapped[int | None]
    quota_remaining: Mapped[int | None]
    futu_checked_at: Mapped[datetime | None]
    massive_status: Mapped[str | None] = mapped_column(default=None)
    massive_detail: Mapped[str | None] = mapped_column(default=None)
    massive_checked_at: Mapped[datetime | None] = mapped_column(default=None)
    tiingo_status: Mapped[str | None] = mapped_column(default=None)
    tiingo_detail: Mapped[str | None] = mapped_column(default=None)
    tiingo_checked_at: Mapped[datetime | None] = mapped_column(default=None)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[str | None]
    action: Mapped[str]
    target: Mapped[str | None]
    detail_json: Mapped[str | None]
    ip: Mapped[str | None]
    created_at: Mapped[datetime]


class UserSymbol(Base):
    __tablename__ = "user_symbols"
    __table_args__ = (UniqueConstraint("owner_id", "code"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    code: Mapped[str]
    name: Mapped[str]
    stock_type: Mapped[str] = mapped_column(default="STOCK")
    listing_date: Mapped[str | None]
    created_at: Mapped[datetime]


class SavedStrategy(Base):
    __tablename__ = "saved_strategies"
    __table_args__ = (
        Index("saved_strategies_owner_updated", "owner_id", "updated_at"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    imported_from_id: Mapped[str | None] = mapped_column(default=None)
    name: Mapped[str]
    description: Mapped[str | None]
    strategy_id: Mapped[str]
    params_json: Mapped[str] = mapped_column(Text)
    period: Mapped[str]
    capital: Mapped[float]
    fee_bps: Mapped[float]
    slippage_bps: Mapped[float]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class SharedStrategy(Base):
    __tablename__ = "shared_strategies"
    __table_args__ = (
        Index("shared_strategies_updated", "updated_at"),
        Index("shared_strategies_imports", "imports_count", "updated_at"),
        Index("shared_strategies_author", "author_id", "updated_at"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    source_preset_id: Mapped[str | None] = mapped_column(default=None)
    name: Mapped[str]
    description: Mapped[str | None]
    strategy_id: Mapped[str]
    params_json: Mapped[str] = mapped_column(Text)
    period: Mapped[str]
    capital: Mapped[float]
    fee_bps: Mapped[float]
    slippage_bps: Mapped[float]
    imports_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class FutuSetting(Base):
    __tablename__ = "futu_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    api_base: Mapped[str]
    api_key: Mapped[str]
    encrypted_private_key: Mapped[str | None] = mapped_column(Text, default=None)
    sign_alg: Mapped[str] = mapped_column(default="Ed25519")
    rate_limit_per_30s: Mapped[int] = mapped_column(default=40)
    time_key_semantics: Mapped[str] = mapped_column(default="bar_start")
    version: Mapped[int] = mapped_column(default=1)
    updated_by: Mapped[str | None] = mapped_column(default=None)
    updated_at: Mapped[datetime]


class MassiveSetting(Base):
    __tablename__ = "massive_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    api_base: Mapped[str]
    api_key: Mapped[str]
    rate_limit_per_minute: Mapped[int] = mapped_column(default=5)
    version: Mapped[int] = mapped_column(default=1)
    updated_by: Mapped[str | None] = mapped_column(default=None)
    updated_at: Mapped[datetime]


class TiingoSetting(Base):
    __tablename__ = "tiingo_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    api_base: Mapped[str]
    api_token: Mapped[str]
    rate_limit_per_hour: Mapped[int] = mapped_column(default=50)
    version: Mapped[int] = mapped_column(default=1)
    updated_by: Mapped[str | None] = mapped_column(default=None)
    updated_at: Mapped[datetime]


class QuotePolicy(Base):
    __tablename__ = "quote_policy"

    id: Mapped[int] = mapped_column(primary_key=True)
    priority: Mapped[str]
    futu_enabled: Mapped[int] = mapped_column(default=1)
    massive_enabled: Mapped[int] = mapped_column(default=1)
    tiingo_enabled: Mapped[int] = mapped_column(default=1)
    version: Mapped[int] = mapped_column(default=1)
    updated_by: Mapped[str | None] = mapped_column(default=None)
    updated_at: Mapped[datetime]
