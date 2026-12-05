import json
import multiprocessing
import os
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from backtest.clock import utcnow
from backtest.config import Settings
from backtest.data.errors import DataError
from backtest.data.futu_client import HistoryClient
from backtest.db.models import Job, ResultRecord
from backtest.db.session import session_scope
from backtest.engine.base import BacktestError
from backtest.jobs.market import materialize
from backtest.jobs.quote import QuoteRequests
from backtest.results.builder import ResultContext
from backtest.results.export import read_json, write_error, write_result_tree


class JobCanceled(Exception):
    pass


class WorkerStopping(Exception):
    pass


def child_entry(
    data_dir: str,
    digest: str,
    config_json: str,
    out_dir: str,
    warnings: list[str],
    job_id: str,
    app_version: str,
) -> None:
    delay = float(os.environ.get("JOB_DELAY_SECONDS", "0") or 0)
    if delay > 0:
        time.sleep(delay)
    destination = Path(out_dir)
    try:
        from backtest.data.snapshot_store import load_snapshot
        from backtest.engine.service import run_with_overview
        from backtest.jobs.market import config_from_payload

        snapshot = load_snapshot(Path(data_dir), digest)
        payload = json.loads(config_json)
        config = config_from_payload(payload)
        result, overview = run_with_overview(
            snapshot,
            config,
            ResultContext(job_id, app_version, utcnow()),
        )
        result["meta"]["warnings"] = [*warnings, *result["meta"]["warnings"]]
        write_result_tree(destination, result, overview)
    except (BacktestError, DataError) as error:
        code = (
            error.code
            if isinstance(error, BacktestError | DataError)
            else "ENGINE_ERROR"
        )
        write_error(destination, code, str(error))
        raise SystemExit(2) from error
    except Exception as error:
        write_error(destination, "ENGINE_ERROR", str(error))
        raise SystemExit(3) from error


def execute_job(
    job_id: str,
    settings: Settings,
    client: HistoryClient,
    factory: sessionmaker[Session],
    stop: Callable[[], bool],
    requests: QuoteRequests,
) -> None:
    last_beat = time.monotonic()
    deadline = last_beat + settings.job_timeout_seconds

    def check() -> None:
        nonlocal last_beat
        if stop():
            raise WorkerStopping
        if _cancel_requested(factory, job_id):
            raise JobCanceled
        now = time.monotonic()
        if now >= deadline:
            raise DataError(
                "JOB_TIMEOUT", f"回测超时（> {settings.job_timeout_seconds} 秒）"
            )
        if now - last_beat >= 5:
            _touch(factory, job_id)
            last_beat = now

    tmp = settings.data_dir / "results" / f"{job_id}.tmp"
    final = settings.data_dir / "results" / job_id
    if tmp.exists():
        _remove(tmp)
    try:
        check()
        _stage(factory, job_id, "fetching_data")
        with session_scope(factory) as session:
            job = session.get(Job, job_id)
            if job is None:
                return
            prepared = materialize(job, settings, client, session, requests, check)
            job.snapshot_hash = prepared.snapshot_hash
            job.stage = "validating"
            payload = json.loads(job.config_json)
            payload["start"] = prepared.config.start.isoformat()
            payload["end"] = prepared.config.end.isoformat()
            job.config_json = json.dumps(payload, ensure_ascii=False)
            job.start_date = prepared.config.start.isoformat()
            job.end_date = prepared.config.end.isoformat()
            config_json = job.config_json
            warnings = list(prepared.warnings)
            digest = prepared.snapshot_hash
        check()
        _stage(factory, job_id, "running_engine")
        ctx = multiprocessing.get_context("spawn")
        process = ctx.Process(
            target=child_entry,
            args=(
                str(settings.data_dir),
                digest,
                config_json,
                str(tmp),
                warnings,
                job_id,
                settings.app_version,
            ),
        )
        process.start()
        try:
            while process.is_alive():
                check()
                process.join(0.2)
            check()
        finally:
            if process.is_alive():
                process.kill()
                process.join(5)
        if process.exitcode == 0 and (tmp / "summary.json").exists():
            _stage(factory, job_id, "saving")
            if final.exists():
                _remove(final)
            tmp.rename(final)
            summary = read_json(final / "summary.json")
            if not isinstance(summary, dict):
                raise DataError("INTERNAL", "结果摘要无效。")
            with session_scope(factory) as session:
                job = session.get(Job, job_id)
                if job is None:
                    return
                meta = summary.get("meta")
                data = meta.get("data") if isinstance(meta, dict) else None
                job.market_hash = (
                    data.get("marketHash") if isinstance(data, dict) else None
                )
                job.compare_key = (
                    summary.get("compareKey")
                    if isinstance(summary.get("compareKey"), str)
                    else None
                )
                job.benchmark_key = (
                    summary.get("benchmarkKey")
                    if isinstance(summary.get("benchmarkKey"), str)
                    else None
                )
                engine = meta.get("engine") if isinstance(meta, dict) else None
                if isinstance(engine, dict):
                    job.engine_name = str(engine.get("name") or "")
                    job.engine_version = str(engine.get("version") or "")
                job.app_version = settings.app_version
                job.status = "succeeded"
                job.stage = None
                job.finished_at = utcnow()
                job.error_code = None
                job.error_message = None
                session.add(
                    ResultRecord(
                        job_id=job_id,
                        summary_json=json.dumps(summary, ensure_ascii=False),
                        dir=str(final),
                        size_bytes=_size(final),
                        created_at=utcnow(),
                    )
                )
            return
        error_path = tmp / "error.json"
        if error_path.exists():
            body = read_json(error_path)
            code = "ENGINE_ERROR"
            message = "回测引擎出错"
            if isinstance(body, dict):
                code = str(body.get("code") or code)
                message = str(body.get("message") or message)
            failed = settings.data_dir / "failed"
            failed.mkdir(parents=True, exist_ok=True)
            (failed / f"{job_id}.log").write_text(
                f"{code}: {message}\n", encoding="utf-8"
            )
            _fail(factory, job_id, code, message)
            _remove(tmp)
            return
        _fail(factory, job_id, "ENGINE_ERROR", "回测进程异常退出。")
    except JobCanceled:
        _mark_canceled(factory, job_id)
        _remove(tmp)
    except WorkerStopping:
        _remove(tmp)
    except (DataError, BacktestError) as error:
        _fail(factory, job_id, error.code, str(error))
        _remove(tmp)
    except Exception as error:
        _fail(factory, job_id, "INTERNAL", str(error))
        _remove(tmp)


def _stage(factory: sessionmaker[Session], job_id: str, stage: str) -> None:
    with session_scope(factory) as session:
        job = session.get(Job, job_id)
        if job is not None:
            job.stage = stage


def _touch(factory: sessionmaker[Session], job_id: str) -> None:
    with session_scope(factory) as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        now = utcnow()
        job.heartbeat_at = now
        if job.worker_id is None:
            return
        from backtest.db.models import Worker

        worker = session.get(Worker, job.worker_id)
        if worker is not None:
            worker.heartbeat_at = now


def _cancel_requested(factory: sessionmaker[Session], job_id: str) -> bool:
    with session_scope(factory) as session:
        job = session.get(Job, job_id)
        return bool(job and job.cancel_requested)


def _mark_canceled(factory: sessionmaker[Session], job_id: str) -> None:
    with session_scope(factory) as session:
        job = session.get(Job, job_id)
        if job is not None and job.status == "running":
            job.status = "canceled"
            job.finished_at = utcnow()
            job.stage = None


def _fail(factory: sessionmaker[Session], job_id: str, code: str, message: str) -> None:
    with session_scope(factory) as session:
        job = session.get(Job, job_id)
        if job is None or job.status in {"succeeded", "canceled"}:
            return
        job.status = "failed"
        job.error_code = code
        job.error_message = message
        job.finished_at = utcnow()
        job.stage = None


def _remove(path: Path) -> None:
    if not path.exists():
        return
    if path.is_file():
        path.unlink()
        return
    for child in sorted(path.rglob("*"), reverse=True):
        if child.is_file() or child.is_symlink():
            child.unlink()
        else:
            child.rmdir()
    path.rmdir()


def _size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def stale_before(seconds: int = 60) -> object:
    return utcnow() - timedelta(seconds=seconds)
