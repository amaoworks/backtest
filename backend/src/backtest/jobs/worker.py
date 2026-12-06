import logging
import signal
import threading

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from backtest.clock import AUDIT_RETENTION, RETENTION, utcnow
from backtest.config import Settings
from backtest.data.futu_client import FutuQuoteClient, HistoryClient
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
                CoverageSegment.symbol,
                CoverageSegment.period,
                CoverageSegment.adjustment,
                func.max(CoverageSegment.generation),
            ).group_by(
                CoverageSegment.symbol,
                CoverageSegment.period,
                CoverageSegment.adjustment,
            )
        ).all()
        cutoff_ts = cutoff.timestamp()
        for symbol, period, adjustment, latest in latest_generations:
            if latest is None or latest <= 1:
                continue
            cache_dir = (
                settings.data_dir / "cache" / "futu" / symbol / period / adjustment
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
                opend_status="down",
            )
        )
    last_probe = time_monotonic()
    last_beat = last_probe
    last_cleanup = last_probe
    while not stop.is_set():
        now = time_monotonic()
        if now - last_cleanup >= 86400:
            cleanup_expired(settings, factory)
            last_cleanup = now
        if now - last_probe >= 60:
            _probe(factory, worker_id, client, requests)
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
) -> None:
    status = "down"
    used = None
    remaining = None
    deadline = time_monotonic() + 2

    def check() -> None:
        if time_monotonic() >= deadline:
            raise TimeoutError

    try:
        quota = requests.call(lambda stop: client.quota(stop=stop), check)
    except Exception as error:
        logger.warning("Futu WebAPI health probe failed: %s", error)
        quota = None
    if quota is not None:
        status = "ok"
        used = quota.used
        remaining = quota.remaining
    with session_scope(factory) as session:
        worker = session.get(Worker, worker_id)
        if worker is None:
            return
        worker.heartbeat_at = utcnow()
        worker.opend_status = status
        worker.opend_checked_at = utcnow()
        worker.quota_used = used
        worker.quota_remaining = remaining


def time_monotonic() -> float:
    import time

    return time.monotonic()


def main() -> None:
    settings = Settings()
    logging.basicConfig(level=settings.log_level)
    client = FutuQuoteClient(
        api_base=settings.futu_api_base,
        api_key=settings.futu_api_key,
        private_key_pem=settings.futu_api_private_key,
        private_key_file=settings.futu_api_private_key_file,
        sign_alg=settings.futu_api_sign_alg,
        rate_limit=settings.futu_rate_limit_per_30s,
    )
    stop = threading.Event()

    def _request_stop(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    serve(settings, client, stop)


if __name__ == "__main__":
    main()
