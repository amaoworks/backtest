import logging
import signal
import threading

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from backtest.clock import AUDIT_RETENTION, RETENTION, utcnow
from backtest.config import Settings
from backtest.data.cache import cache_directory
from backtest.data.errors import DataError
from backtest.data.futu_client import HistoryClient
from backtest.data.quote_config import CompositeQuoteClient, SourceProbe
from backtest.db.models import AuditLog, CoverageSegment, Job, Upload, Worker
from backtest.db.session import make_session_factory, session_scope
from backtest.ids import new_id
from backtest.jobs.quote import QuoteRequests
from backtest.jobs.runner import _remove, execute_job

logger = logging.getLogger(__name__)


def recover_interrupted(factory: sessionmaker[Session]) -> None:
    """Requeue running jobs left by a worker that is no longer alive.

    Startup is the proof the previous process is gone. A heartbeat written
    a few seconds ago must not pin the job in ``running`` until it goes stale.
    """
    with session_scope(factory) as session:
        rows = session.scalars(select(Job).where(Job.status == "running")).all()
        for job in rows:
            if job.attempt < job.max_attempts:
                job.status = "queued"
                job.worker_id = None
                job.stage = None
            else:
                job.status = "failed"
                job.error_code = "INTERRUPTED"
                job.error_message = "服务重启导致任务中断"
                job.finished_at = utcnow()
                job.stage = None


def claim_job(factory: sessionmaker[Session], worker_id: str) -> str | None:
    now = utcnow()
    with session_scope(factory) as session:
        job_id = session.scalar(
            update(Job)
            .where(
                Job.id
                == select(Job.id)
                .where(Job.status == "queued", Job.deleted_at.is_(None))
                .order_by(Job.created_at)
                .limit(1)
                .scalar_subquery()
            )
            .values(
                status="running",
                worker_id=worker_id,
                started_at=now,
                heartbeat_at=now,
                attempt=Job.attempt + 1,
            )
            .returning(Job.id)
        )
        return str(job_id) if job_id else None


def cleanup_expired(settings: Settings, factory: sessionmaker[Session]) -> None:
    cutoff = utcnow() - RETENTION
    with session_scope(factory) as session:
        jobs = session.scalars(
            select(Job).where(Job.deleted_at.is_not(None), Job.deleted_at < cutoff)
        ).all()
        for job in jobs:
            _remove(settings.data_dir / "results" / job.id)
        uploads = session.scalars(
            select(Upload).where(
                Upload.deleted_at.is_not(None), Upload.deleted_at < cutoff
            )
        ).all()
        for upload in uploads:
            if upload.path:
                path = settings.data_dir / upload.path
                if path.exists():
                    path.unlink()
        referenced = {
            value
            for value in session.scalars(
                select(Job.snapshot_hash).where(
                    Job.deleted_at.is_(None), Job.snapshot_hash.is_not(None)
                )
            ).all()
            if value
        }
        from backtest.db.models import SnapshotRecord

        for record in session.scalars(
            select(SnapshotRecord).where(SnapshotRecord.created_at < cutoff)
        ).all():
            if record.hash in referenced:
                continue
            path = settings.data_dir / record.path
            meta = path.with_suffix(".json")
            if path.exists():
                path.unlink()
            if meta.exists():
                meta.unlink()
            session.delete(record)
        old_audit = session.scalars(
            select(AuditLog).where(AuditLog.created_at < utcnow() - AUDIT_RETENTION)
        ).all()
        for row in old_audit:
            session.delete(row)
        latest_generations = session.execute(
            select(
                CoverageSegment.namespace,
                CoverageSegment.symbol,
                CoverageSegment.period,
                CoverageSegment.adjustment,
                func.max(CoverageSegment.generation),
            ).group_by(
                CoverageSegment.namespace,
                CoverageSegment.symbol,
                CoverageSegment.period,
                CoverageSegment.adjustment,
            )
        ).all()
        cutoff_ts = cutoff.timestamp()
        for namespace, symbol, period, adjustment, latest in latest_generations:
            if latest is None or latest <= 1:
                continue
            cache_dir = cache_directory(
                settings.data_dir, namespace, symbol, period, adjustment
            )
            if not cache_dir.exists():
                continue
            for entry in cache_dir.iterdir():
                if not entry.is_dir() or not entry.name.startswith("gen-"):
                    continue
                try:
                    gen = int(entry.name.removeprefix("gen-"))
                except ValueError:
                    continue
                if gen < latest and entry.stat().st_mtime < cutoff_ts:
                    _remove(entry)


def serve(settings: Settings, client: HistoryClient, stop: threading.Event) -> None:
    factory = make_session_factory(settings.sqlite_url())
    recover_interrupted(factory)
    cleanup_expired(settings, factory)
    requests = QuoteRequests()
    worker_id = new_id()
    with session_scope(factory) as session:
        session.add(
            Worker(
                id=worker_id,
                started_at=utcnow(),
                heartbeat_at=utcnow(),
                version=settings.app_version,
                futu_status="down",
                futu_detail=None,
            )
        )
    now = time_monotonic()
    last_probe = now - 60
    last_beat = now
    last_cleanup = now
    logged_unconfigured = [False]
    last_config_version: int | None = None
    while not stop.is_set():
        now = time_monotonic()
        if now - last_cleanup >= 86400:
            cleanup_expired(settings, factory)
            last_cleanup = now
        version_fn = getattr(client, "config_version", None)
        raw_version = version_fn() if callable(version_fn) else None
        current_version = raw_version if isinstance(raw_version, int) else None
        config_changed = (
            current_version is not None and current_version != last_config_version
        )
        if config_changed:
            logged_unconfigured[0] = False
        if config_changed or now - last_probe >= 60:
            _probe(
                factory,
                worker_id,
                client,
                requests,
                stop,
                logged_unconfigured=logged_unconfigured,
            )
            last_config_version = current_version
            last_probe = now
            last_beat = now
        elif now - last_beat >= 5:
            _beat(factory, worker_id)
            last_beat = now
        job_id = claim_job(factory, worker_id)
        if job_id is None:
            stop.wait(0.2 if settings.app_env == "dev" else 1)
            continue
        execute_job(job_id, settings, client, factory, stop.is_set, requests)


def _beat(factory: sessionmaker[Session], worker_id: str) -> None:
    with session_scope(factory) as session:
        worker = session.get(Worker, worker_id)
        if worker is not None:
            worker.heartbeat_at = utcnow()


def _probe(
    factory: sessionmaker[Session],
    worker_id: str,
    client: HistoryClient,
    requests: QuoteRequests,
    stop: threading.Event,
    *,
    logged_unconfigured: list[bool],
) -> None:
    status = "down"
    detail: str | None = "行情暂不可用"
    used = None
    remaining = None
    composite = client if isinstance(client, CompositeQuoteClient) else None
    report = None
    configured = getattr(client, "configured", True)
    if not configured:
        fallback = getattr(client, "unconfigured_detail", None)
        detail = (
            fallback
            if isinstance(fallback, str) and fallback
            else "未配置富途 WebAPI 的 AppKey 或私钥。"
        )
        if not logged_unconfigured[0]:
            logger.info("Quote source disabled: %s", detail)
            logged_unconfigured[0] = True
    else:
        deadline = time_monotonic() + 20

        def check() -> None:
            if stop.is_set():
                raise InterruptedError
            if time_monotonic() >= deadline:
                raise TimeoutError

        try:
            if composite is None:
                quota = requests.call(
                    lambda abandoned: client.quota(stop=abandoned), check
                )
            else:
                report, quota = requests.call(
                    lambda abandoned: composite.probe_sources(stop=abandoned), check
                )
        except InterruptedError:
            return
        except TimeoutError:
            detail = "行情健康检查超时。"
            logger.warning("Quote health probe timed out")
            quota = None
        except DataError as error:
            detail = str(error)
            logger.warning("Quote health probe failed: %s", error)
            quota = None
        except Exception as error:
            logger.warning("Quote health probe failed: %s", error)
            quota = None
        if quota is not None:
            status = "ok"
            detail = None
            used = quota.used
            remaining = quota.remaining
    with session_scope(factory) as session:
        worker = session.get(Worker, worker_id)
        if worker is None:
            return
        worker.heartbeat_at = utcnow()
        checked = utcnow()
        if composite is not None:
            fallback = SourceProbe("down" if configured else "off", detail)
            for name in ("futu", "massive", "tiingo"):
                item = report[name] if report is not None else fallback
                setattr(worker, f"{name}_status", item.status)
                setattr(worker, f"{name}_detail", item.detail)
                setattr(worker, f"{name}_checked_at", checked)
            futu = report["futu"] if report is not None else fallback
            worker.quota_used = futu.used
            worker.quota_remaining = futu.remaining
        else:
            worker.futu_status = status
            worker.futu_detail = detail
            worker.futu_checked_at = checked
            worker.quota_used = used
            worker.quota_remaining = remaining


def time_monotonic() -> float:
    import time

    return time.monotonic()


def main() -> None:
    settings = Settings()
    logging.basicConfig(level=settings.log_level)
    factory = make_session_factory(settings.sqlite_url())
    client = CompositeQuoteClient(factory, settings)
    stop = threading.Event()

    def _request_stop(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    try:
        serve(settings, client, stop)
    finally:
        client.close()


if __name__ == "__main__":
    main()
