import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from backtest.clock import aware_now, utcnow
from backtest.config import Settings
from backtest.data.cache import load_bars
from backtest.data.calendar import previous_session
from backtest.data.errors import DataError
from backtest.data.futu_client import FutuQuoteClient, HistoryClient
from backtest.data.parquet_io import read_bars
from backtest.data.snapshot import Bar, DataSource, Snapshot
from backtest.data.snapshot_store import load_snapshot, store_snapshot
from backtest.data.validate import prepare_market
from backtest.db.coverage import CoverageStore
from backtest.db.models import Job, Upload
from backtest.jobs.quote import QuoteRequests
from backtest.strategies.schemas import Period, RunConfig, SmaCross


@dataclass(frozen=True, slots=True)
class PreparedRun:
    snapshot: Snapshot
    config: RunConfig
    warnings: tuple[str, ...]
    snapshot_hash: str


def config_from_payload(payload: dict[str, object]) -> RunConfig:
    return RunConfig.model_validate(
        {
            "start": payload["start"],
            "end": payload["end"],
            "capital": payload["capital"],
            "fee_bps": payload.get("fee_bps", 1),
            "slippage_bps": payload.get("slippage_bps", 2),
            "label": payload.get("label"),
            "strategy": payload["strategy"],
        }
    )


def materialize(
    job: Job,
    settings: Settings,
    client: HistoryClient,
    session: Session,
    requests: QuoteRequests,
    check: Callable[[], None],
) -> PreparedRun:
    payload = json.loads(job.config_json)
    if job.snapshot_hash:
        snapshot = load_snapshot(settings.data_dir, job.snapshot_hash)
        config = config_from_payload(payload)
        warnings: list[str] = []
        if snapshot.adjustment == "none":
            warnings.append("不复权数据可能包含拆合股跳变，整股持仓结果可能失真。")
        return PreparedRun(snapshot, config, tuple(warnings), job.snapshot_hash)

    data = payload["data"]
    if not isinstance(data, dict):
        raise DataError("VALIDATION_ERROR", "行情配置无效。")
    config = config_from_payload(payload)
    if data.get("source") == "upload":
        upload = session.get(Upload, str(data.get("upload_id")))
        if (
            upload is None
            or upload.deleted_at is not None
            or upload.owner_id != job.owner_id
        ):
            raise DataError("VALIDATION_ERROR", "上传的行情不存在。")
        bars = tuple(read_bars(settings.data_dir / str(upload.path)))
        period = upload.period or "1d"
        adjustment = upload.adjustment or "unknown"
        symbol = upload.symbol or ""
        source: DataSource = "upload"
        upload_id = upload.id
    else:
        symbol = str(data.get("symbol") or "")
        period = str(data.get("period") or "1d")
        adjustment = str(data.get("adjustment") or "qfq")
        source = "futu"
        upload_id = None
        bars = _futu_bars(
            settings,
            client,
            session,
            symbol,
            period,
            adjustment,
            config,
            requests,
            check,
        )
    if period not in ("1d", "5m"):
        raise DataError("VALIDATION_ERROR", "周期只支持日线或 5 分钟线。")
    prepared = prepare_market(
        bars,
        period=period,  # type: ignore[arg-type]
        start=config.start,
        end=config.end,
        now=aware_now(),
    )
    warnings = list(prepared.warnings)
    if adjustment == "none":
        warnings.append("不复权数据可能包含拆合股跳变，整股持仓结果可能失真。")
    warmup = tuple(bar for bar in bars if bar.trading_date < prepared.start)
    snapshot = Snapshot(
        symbol,
        period,  # type: ignore[arg-type]
        adjustment,  # type: ignore[arg-type]
        source,
        warmup + prepared.bars,
        upload_id,
    )
    snapped = config.model_copy(update={"start": prepared.start, "end": prepared.end})
    digest = store_snapshot(settings.data_dir, snapshot)
    _remember_snapshot(session, snapshot, digest)
    return PreparedRun(snapshot, snapped, tuple(warnings), digest)


def _futu_bars(
    settings: Settings,
    client: HistoryClient,
    session: Session,
    symbol: str,
    period: str,
    adjustment: str,
    config: RunConfig,
    requests: QuoteRequests,
    check: Callable[[], None],
) -> tuple[Bar, ...]:
    start = _warmup_start(config, period, config.start)  # type: ignore[arg-type]
    store = CoverageStore(session)

    def before_fetch() -> None:
        ensure_quota = getattr(client, "ensure_quota", None)
        if ensure_quota is None:
            return
        known = store.symbols_since(utcnow() - timedelta(days=30))
        if isinstance(client, FutuQuoteClient):
            futu: FutuQuoteClient = client
            requests.call(
                lambda stop: futu.ensure_quota(symbol, known, stop=stop), check
            )
        else:
            requests.call(lambda _: ensure_quota(symbol, known), check)

    def history_rows(
        code: str, first: date, last: date, period: Period, adjustment: str
    ) -> list[dict[str, object]]:
        if isinstance(client, FutuQuoteClient):
            futu: FutuQuoteClient = client
            return requests.call(
                lambda stop: futu.history_rows(
                    code, first, last, period, adjustment, stop=stop
                ),
                check,
            )
        return requests.call(
            lambda _: client.history_rows(code, first, last, period, adjustment), check
        )

    return load_bars(
        root=settings.data_dir,
        store=store,
        history_rows=history_rows,
        symbol=symbol,
        period=period,  # type: ignore[arg-type]
        adjustment=adjustment,
        start=start,
        end=config.end,
        now=aware_now(),
        time_semantics=settings.futu_time_key_semantics,
        before_fetch=before_fetch,
    )


def _warmup_start(config: RunConfig, period: str, start: date) -> date:
    if not isinstance(config.strategy, SmaCross):
        return start
    count = (
        config.strategy.params.slow + 1
        if period == "1d"
        else math.ceil((config.strategy.params.slow + 1) / 78) + 1
    )
    day = start
    for _ in range(count):
        day = previous_session(day)
    return day


def _remember_snapshot(session: Session, snapshot: Snapshot, digest: str) -> None:
    from backtest.db.models import SnapshotRecord

    if session.get(SnapshotRecord, digest) is not None:
        return
    path = settings_path(snapshot, digest)
    session.add(
        SnapshotRecord(
            hash=digest,
            source=snapshot.source,
            symbol=snapshot.symbol,
            period=snapshot.period,
            adjustment=snapshot.adjustment,
            first_ts=snapshot.bars[0].ts_close if snapshot.bars else None,
            last_ts=snapshot.bars[-1].ts_close if snapshot.bars else None,
            rows=len(snapshot.bars),
            path=path,
            created_at=utcnow(),
        )
    )


def settings_path(snapshot: Snapshot, digest: str) -> str:
    del snapshot
    return f"snapshots/{digest[:2]}/{digest}.parquet"
