import hashlib
import logging
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backtest.clock import isoformat
from backtest.config import Settings
from backtest.data.calendar import expected_labels, previous_session, sessions_between
from backtest.data.errors import DataError
from backtest.data.futu_client import Quota, Sender, SymbolInfo
from backtest.data.futu_config import (
    ManagedFutuClient,
    mask_api_key,
)
from backtest.data.massive_client import MassiveQuoteClient
from backtest.data.snapshot import ET
from backtest.data.tiingo_client import TiingoQuoteClient
from backtest.db.models import MassiveSetting, QuotePolicy, TiingoSetting
from backtest.db.session import session_scope
from backtest.strategies.schemas import Period

logger = logging.getLogger(__name__)

SourceName = Literal["futu", "massive", "tiingo"]
_SOURCES: tuple[SourceName, ...] = ("futu", "massive", "tiingo")
_LABELS = {"futu": "富途", "massive": "Massive", "tiingo": "Tiingo"}
_CONTINUE = {
    "DATA_SOURCE_UNAVAILABLE",
    "FUTU_PERMISSION_DENIED",
    "FUTU_QUOTA_EXCEEDED",
    "QUOTE_WINDOW",
}


@dataclass(frozen=True, slots=True)
class EffectiveTokenConfig:
    source: Literal["database", "env"]
    version: int
    api_base: str
    api_key: str
    rate_limit: int
    updated_at: datetime | None
    updated_by: str | None


@dataclass(frozen=True, slots=True)
class EffectiveQuotePolicy:
    source: Literal["database", "env"]
    version: int
    priority: tuple[SourceName, ...]
    futu_enabled: bool
    massive_enabled: bool
    tiingo_enabled: bool
    updated_at: datetime | None
    updated_by: str | None

    def enabled(self, name: str) -> bool:
        if name == "futu":
            return self.futu_enabled
        if name == "massive":
            return self.massive_enabled
        return self.tiingo_enabled


@dataclass(frozen=True, slots=True)
class SourceProbe:
    status: str
    detail: str | None
    used: int | None = None
    remaining: int | None = None


def parse_priority(raw: str) -> tuple[SourceName, ...]:
    parts = [item.strip() for item in raw.split(",") if item.strip()]
    if len(parts) == 3 and set(parts) == set(_SOURCES):
        return (parts[0], parts[1], parts[2])  # type: ignore[return-value]
    return _SOURCES


def load_quote_policy(session: Session, settings: Settings) -> EffectiveQuotePolicy:
    row = session.get(QuotePolicy, 1)
    if row is not None:
        return EffectiveQuotePolicy(
            source="database",
            version=row.version,
            priority=parse_priority(row.priority),
            futu_enabled=bool(row.futu_enabled),
            massive_enabled=bool(row.massive_enabled),
            tiingo_enabled=bool(row.tiingo_enabled),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )
    return EffectiveQuotePolicy(
        source="env",
        version=0,
        priority=parse_priority(settings.quote_source_priority),
        futu_enabled=True,
        massive_enabled=True,
        tiingo_enabled=True,
        updated_at=None,
        updated_by=None,
    )


def load_massive_config(session: Session, settings: Settings) -> EffectiveTokenConfig:
    row = session.get(MassiveSetting, 1)
    if row is not None:
        return EffectiveTokenConfig(
            source="database",
            version=row.version,
            api_base=row.api_base,
            api_key=row.api_key,
            rate_limit=row.rate_limit_per_minute,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )
    return EffectiveTokenConfig(
        source="env",
        version=0,
        api_base=settings.massive_api_base,
        api_key=settings.massive_api_key.strip(),
        rate_limit=settings.massive_rate_limit_per_minute,
        updated_at=None,
        updated_by=None,
    )


def load_tiingo_config(session: Session, settings: Settings) -> EffectiveTokenConfig:
    row = session.get(TiingoSetting, 1)
    if row is not None:
        return EffectiveTokenConfig(
            source="database",
            version=row.version,
            api_base=row.api_base,
            api_key=row.api_token,
            rate_limit=row.rate_limit_per_hour,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )
    return EffectiveTokenConfig(
        source="env",
        version=0,
        api_base=settings.tiingo_api_base,
        api_key=settings.tiingo_api_token.strip(),
        rate_limit=settings.tiingo_rate_limit_per_hour,
        updated_at=None,
        updated_by=None,
    )


def public_token_config(config: EffectiveTokenConfig) -> dict[str, object]:
    return {
        "source": config.source,
        "api_base": config.api_base,
        "api_key_masked": mask_api_key(config.api_key),
        "has_api_key": bool(config.api_key),
        "rate_limit": config.rate_limit,
        "updated_at": isoformat(config.updated_at),
        "updated_by": config.updated_by,
    }


def public_policy(policy: EffectiveQuotePolicy) -> dict[str, object]:
    return {
        "source": policy.source,
        "priority": list(policy.priority),
        "enabled": {
            "futu": policy.futu_enabled,
            "massive": policy.massive_enabled,
            "tiingo": policy.tiingo_enabled,
        },
        "updated_at": isoformat(policy.updated_at),
        "updated_by": policy.updated_by,
    }


class ManagedMassiveClient:
    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        *,
        sender: Sender | None = None,
    ) -> None:
        self._factory = factory
        self._settings = settings
        self._sender = sender
        self._lock = threading.Lock()
        self._version: int | None = None
        self._inner: MassiveQuoteClient | None = None

    def config_version(self) -> int:
        with session_scope(self._factory) as session:
            version = session.scalar(
                select(MassiveSetting.version).where(MassiveSetting.id == 1)
            )
            return int(version) if version is not None else 0

    def _current(self) -> MassiveQuoteClient:
        version = self.config_version()
        with self._lock:
            if self._inner is not None and self._version == version:
                return self._inner
        with session_scope(self._factory) as session:
            effective = load_massive_config(session, self._settings)
        fresh = MassiveQuoteClient(
            api_base=effective.api_base,
            api_key=effective.api_key,
            rate_limit_per_minute=max(1, effective.rate_limit),
            sender=self._sender,
        )
        old: MassiveQuoteClient | None = None
        with self._lock:
            old = self._inner
            self._inner = fresh
            self._version = effective.version
            client = fresh
        if old is not None:
            old.close()
        return client

    @property
    def configured(self) -> bool:
        return self._current().configured

    @property
    def time_semantics(self) -> str:
        return "bar_start"

    def supports(self, period: str, adjustment: str) -> bool:
        return period in {"1d", "5m"} and adjustment == "none"

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]:
        return self._current().history_rows(
            code, start, end, period, adjustment, stop=stop
        )

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        return self._current().quota(stop=stop)

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        self._current().ensure_quota(code, known_symbols, stop=stop)

    def symbol(self, code: str) -> SymbolInfo:
        return self._current().symbol(code)

    def close(self) -> None:
        with self._lock:
            inner = self._inner
            self._inner = None
            self._version = None
        if inner is not None:
            inner.close()


class ManagedTiingoClient:
    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        *,
        sender: Sender | None = None,
    ) -> None:
        self._factory = factory
        self._settings = settings
        self._sender = sender
        self._lock = threading.Lock()
        self._version: int | None = None
        self._inner: TiingoQuoteClient | None = None

    def config_version(self) -> int:
        with session_scope(self._factory) as session:
            version = session.scalar(
                select(TiingoSetting.version).where(TiingoSetting.id == 1)
            )
            return int(version) if version is not None else 0

    def _current(self) -> TiingoQuoteClient:
        version = self.config_version()
        with self._lock:
            if self._inner is not None and self._version == version:
                return self._inner
        with session_scope(self._factory) as session:
            effective = load_tiingo_config(session, self._settings)
        fresh = TiingoQuoteClient(
            api_base=effective.api_base,
            api_token=effective.api_key,
            rate_limit_per_hour=max(1, effective.rate_limit),
            sender=self._sender,
        )
        old: TiingoQuoteClient | None = None
        with self._lock:
            old = self._inner
            self._inner = fresh
            self._version = effective.version
            client = fresh
        if old is not None:
            old.close()
        return client

    @property
    def configured(self) -> bool:
        return self._current().configured

    @property
    def time_semantics(self) -> str:
        return "bar_start"

    def supports(self, period: str, adjustment: str) -> bool:
        if period == "1d" and adjustment in {"none", "qfq"}:
            return True
        return period == "5m" and adjustment == "none"

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]:
        return self._current().history_rows(
            code, start, end, period, adjustment, stop=stop
        )

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        return self._current().quota(stop=stop)

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        self._current().ensure_quota(code, known_symbols, stop=stop)

    def symbol(self, code: str) -> SymbolInfo:
        return self._current().symbol(code)

    def close(self) -> None:
        with self._lock:
            inner = self._inner
            self._inner = None
            self._version = None
        if inner is not None:
            inner.close()


class CompositeQuoteClient:
    """按后台顺序拼接富途、Massive 和 Tiingo。先到的源占住已有 K 线，后面的源只补缺口。"""

    unconfigured_detail = "未配置行情源。请在管理后台填写富途、Massive 或 Tiingo。"

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        *,
        futu_sender: Sender | None = None,
        massive_sender: Sender | None = None,
        tiingo_sender: Sender | None = None,
        sync_clock: bool | None = None,
    ) -> None:
        self._factory = factory
        self._settings = settings
        self._futu = ManagedFutuClient(
            factory, settings, sender=futu_sender, sync_clock=sync_clock
        )
        self._massive = ManagedMassiveClient(factory, settings, sender=massive_sender)
        self._tiingo = ManagedTiingoClient(factory, settings, sender=tiingo_sender)
        self._lock = threading.Lock()
        self._probe: dict[SourceName, SourceProbe] = {}

    def config_version(self) -> int:
        with session_scope(self._factory) as session:
            policy = session.scalar(
                select(QuotePolicy.version).where(QuotePolicy.id == 1)
            )
        raw = (
            f"{int(policy) if policy is not None else 0}:"
            f"{self._futu.config_version()}:"
            f"{self._massive.config_version()}:"
            f"{self._tiingo.config_version()}"
        )
        digest = hashlib.sha256(raw.encode()).digest()
        return int.from_bytes(digest[:4], "big")

    @property
    def configured(self) -> bool:
        policy = self._policy()
        return any(
            policy.enabled(name) and self._client(name).configured for name in _SOURCES
        )

    @property
    def time_semantics(self) -> str:
        # history_rows rewrites a bar-end source to bar-start timestamps.
        return "bar_start"

    @property
    def cache_namespace(self) -> str:
        policy = self._policy()
        active: list[str] = []
        for name in policy.priority:
            client = self._client(name)
            if policy.enabled(name) and client.configured:
                active.append(f"{name}:{client.config_version()}")
        if len(active) == 1 and active[0].startswith("futu:"):
            return "futu"
        if not active:
            return "futu"
        raw = ",".join(policy.priority) + "|" + "|".join(active)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def source_probe(self) -> dict[SourceName, SourceProbe]:
        with self._lock:
            return dict(self._probe)

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: Period,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]:
        if period not in {"1d", "5m"} or adjustment not in {"none", "qfq"}:
            raise DataError("VALIDATION_ERROR", "周期或复权方式无效。")
        policy = self._policy()
        providers = [
            name
            for name in policy.priority
            if policy.enabled(name)
            and self._client(name).configured
            and self._client(name).supports(period, adjustment)
        ]
        if not providers:
            raise DataError(
                "DATA_SOURCE_UNAVAILABLE",
                "没有已启用的行情源能提供这一周期和复权。"
                "前复权日 K 用富途或 Tiingo；5 分钟前复权只走富途；Massive 只提供不复权。",
            )
        wanted = list(sessions_between(start, end))
        covered: dict[date, dict[str, dict[str, object]]] = {}
        errors: list[str] = []
        for name in providers:
            missing = [
                day for day in wanted if not _complete(covered.get(day), day, period)
            ]
            if not missing:
                break
            client = self._client(name)
            for span_start, span_end in _spans(missing):
                if stop is not None and stop.is_set():
                    raise InterruptedError("行情请求已取消。")
                try:
                    rows = client.history_rows(
                        code, span_start, span_end, period, adjustment, stop=stop
                    )
                except DataError as error:
                    if error.code not in _CONTINUE:
                        raise
                    errors.append(f"{_LABELS[name]}：{error}")
                    break
                _merge(covered, _normalize_rows(client, rows, period), period)
        empty = [day for day in wanted if not covered.get(day)]
        if empty and errors and not any(covered.get(day) for day in wanted):
            raise DataError("DATA_SOURCE_UNAVAILABLE", "；".join(errors))
        if empty and errors:
            listed = ", ".join(day.isoformat() for day in empty[:8])
            raise DataError(
                "DATA_INSUFFICIENT",
                f"所选区间行情不完整：{listed}。{'；'.join(errors)}",
            )
        flat: list[dict[str, object]] = []
        for day in wanted:
            slots = covered.get(day)
            if not slots:
                continue
            flat.extend(slots[label] for label in sorted(slots))
        return flat

    def probe_sources(
        self, *, stop: threading.Event | None = None
    ) -> tuple[dict[SourceName, SourceProbe], Quota | None]:
        policy = self._policy()
        report: dict[SourceName, SourceProbe] = {}
        futu_quota: Quota | None = None
        for name in _SOURCES:
            client = self._client(name)
            if not policy.enabled(name) or not client.configured:
                report[name] = SourceProbe("off", None)
                continue
            try:
                quota = client.quota(stop=stop)
            except InterruptedError:
                raise
            except DataError as error:
                report[name] = SourceProbe("down", str(error))
                continue
            except Exception as error:
                logger.warning("%s health probe failed", name, exc_info=True)
                detail = str(error) or "连接失败"
                report[name] = SourceProbe("down", detail)
                continue
            used = quota.used if name == "futu" else None
            remaining = quota.remaining if name == "futu" else None
            report[name] = SourceProbe("ok", None, used, remaining)
            if name == "futu":
                futu_quota = quota
        return report, futu_quota

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        report, futu_quota = self.probe_sources(stop=stop)
        with self._lock:
            self._probe = report
        if not any(item.status == "ok" for item in report.values()):
            errors = [
                f"{_LABELS[name]}：{item.detail}"
                for name, item in report.items()
                if item.status == "down"
            ]
            raise DataError(
                "DATA_SOURCE_UNAVAILABLE",
                "；".join(errors) or self.unconfigured_detail,
            )
        return futu_quota or Quota(0, 0, frozenset())

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: threading.Event | None = None
    ) -> None:
        policy = self._policy()
        errors: list[DataError] = []
        saw = False
        for name in policy.priority:
            client = self._client(name)
            if not policy.enabled(name) or not client.configured:
                continue
            saw = True
            try:
                client.ensure_quota(code, known_symbols, stop=stop)
                return
            except DataError as error:
                if error.code not in _CONTINUE:
                    raise
                errors.append(error)
        if errors:
            raise errors[-1]
        if not saw:
            raise DataError("DATA_SOURCE_UNAVAILABLE", self.unconfigured_detail)

    def symbol(self, code: str) -> SymbolInfo:
        policy = self._policy()
        errors: list[DataError] = []
        for name in policy.priority:
            client = self._client(name)
            if not policy.enabled(name) or not client.configured:
                continue
            try:
                return client.symbol(code)
            except DataError as error:
                errors.append(error)
        if errors:
            raise errors[-1]
        raise DataError("DATA_SOURCE_UNAVAILABLE", self.unconfigured_detail)

    def close(self) -> None:
        self._futu.close()
        self._massive.close()
        self._tiingo.close()

    def _policy(self) -> EffectiveQuotePolicy:
        with session_scope(self._factory) as session:
            return load_quote_policy(session, self._settings)

    def _client(
        self, name: str
    ) -> ManagedFutuClient | ManagedMassiveClient | ManagedTiingoClient:
        if name == "massive":
            return self._massive
        if name == "tiingo":
            return self._tiingo
        return self._futu


def _normalize_rows(
    client: object, rows: list[dict[str, object]], period: str
) -> list[dict[str, object]]:
    semantics = getattr(client, "time_semantics", "bar_start")
    if period != "5m" or semantics != "bar_end":
        return rows
    shifted: list[dict[str, object]] = []
    for row in rows:
        key = str(row.get("time_key") or "")
        if len(key) < 19:
            shifted.append(row)
            continue
        parsed = datetime.strptime(key[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ET)
        start = parsed - timedelta(minutes=5)
        updated = dict(row)
        updated["time_key"] = start.strftime("%Y-%m-%d %H:%M:%S")
        shifted.append(updated)
    return shifted


def _merge(
    covered: dict[date, dict[str, dict[str, object]]],
    rows: list[dict[str, object]],
    period: str,
) -> None:
    for row in rows:
        located = _locate(str(row.get("time_key") or ""), period)
        if located is None:
            continue
        day, label = located
        covered.setdefault(day, {}).setdefault(label, row)


def _locate(time_key: str, period: str) -> tuple[date, str] | None:
    if len(time_key) < 10:
        return None
    try:
        day = date.fromisoformat(time_key[:10])
    except ValueError:
        return None
    if period == "1d":
        return day, "16:00"
    if len(time_key) < 19:
        return None
    parsed = datetime.strptime(time_key[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ET)
    close = parsed + timedelta(minutes=5)
    return close.date(), close.strftime("%H:%M")


def _complete(
    slots: dict[str, dict[str, object]] | None, day: date, period: Period
) -> bool:
    if not slots:
        return False
    return set(expected_labels(day, period)) <= set(slots)


def _spans(days: list[date]) -> list[tuple[date, date]]:
    ordered = sorted(days)
    spans: list[tuple[date, date]] = []
    start = previous = ordered[0]
    for day in ordered[1:]:
        if previous_session(day) == previous:
            previous = day
            continue
        spans.append((start, previous))
        start = previous = day
    spans.append((start, previous))
    return spans
