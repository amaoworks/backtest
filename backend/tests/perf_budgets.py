"""Wall-clock checks for the SPEC job and result-read budgets."""

import hashlib
import multiprocessing as mp
import os
import secrets
import tempfile
import time
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.orm import sessionmaker

from backtest.data.cache import load_bars
from backtest.data.calendar import sessions_between
from backtest.data.futu_client import Quota, SymbolInfo
from backtest.data.snapshot import Snapshot
from backtest.db.base import Base
from backtest.db.coverage import CoverageStore
from backtest.db.session import make_engine
from backtest.engine.service import run_with_overview
from backtest.results.builder import ResultContext
from backtest.results.export import write_result_tree
from backtest.strategies.schemas import BuyHold, RunConfig

ET = ZoneInfo("America/New_York")


class Rows:
    def __init__(self) -> None:
        self.calls = 0

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
        *,
        stop: object = None,
    ) -> list[dict[str, object]]:
        del code, adjustment, stop
        self.calls += 1
        rows = []
        for day in sessions_between(start, end):
            if period == "1d":
                rows.append(_daily(day))
            else:
                rows.extend(_intraday(day))
        return rows

    def quota(self, *, stop: object = None) -> Quota:
        del stop
        raise NotImplementedError

    def ensure_quota(
        self, code: str, known_symbols: set[str], *, stop: object = None
    ) -> None:
        del code, known_symbols, stop

    def symbol(self, code: str) -> SymbolInfo:
        raise NotImplementedError


def _daily(day: date) -> dict[str, object]:
    return {
        "time_key": day.isoformat(),
        "open": 100,
        "high": 101,
        "low": 99,
        "close": 100.2,
        "volume": 10,
    }


def _intraday(day: date) -> list[dict[str, object]]:
    rows = []
    cursor = datetime.combine(day, dtime(9, 30), ET)
    for _ in range(78):
        rows.append(
            {
                "time_key": cursor.strftime("%Y-%m-%d %H:%M:%S"),
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100.2,
                "volume": 10,
            }
        )
        cursor += timedelta(minutes=5)
    return rows


def _run_cached(
    root: Path,
    store: CoverageStore,
    client: Rows,
    period: str,
    start: date,
    end: date,
    dest: str,
) -> float:
    now = datetime(2026, 6, 1, 18, tzinfo=ET)
    started = time.perf_counter()
    bars = load_bars(
        root=root,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period=period,  # type: ignore[arg-type]
        adjustment="none",
        start=start,
        end=end,
        now=now,
        time_semantics="bar_start",
    )
    assert client.calls == 0
    snapshot = Snapshot("US.SPY", period, "none", "futu", bars)  # type: ignore[arg-type]
    config = RunConfig(
        start=bars[0].trading_date,
        end=bars[-1].trading_date,
        capital=25000,
        strategy=BuyHold(),
    )
    result, overview = run_with_overview(
        snapshot,
        config,
        ResultContext(dest, "0.1.0", datetime(2026, 6, 1, tzinfo=ET)),
    )
    write_result_tree(root / "results" / dest, result, overview)
    return time.perf_counter() - started


def _warm(
    root: Path, store: CoverageStore, client: Rows, period: str, start: date, end: date
) -> None:
    now = datetime(2026, 6, 1, 18, tzinfo=ET)
    load_bars(
        root=root,
        store=store,
        history_rows=client.history_rows,
        symbol="US.SPY",
        period=period,  # type: ignore[arg-type]
        adjustment="none",
        start=start,
        end=end,
        now=now,
        time_semantics="bar_start",
    )
    client.calls = 0


def _concurrent_job(payload: tuple[str, str, str, str, str]) -> float:
    root_s, period, start_s, end_s, dest = payload
    root = Path(root_s)
    engine = make_engine(f"sqlite:///{root / 'app.db'}")
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    client = Rows()
    try:
        return _run_cached(
            root,
            CoverageStore(session),
            client,
            period,
            date.fromisoformat(start_s),
            date.fromisoformat(end_s),
            dest,
        )
    finally:
        session.close()
        engine.dispose()


def _time_reads(result_dir: Path) -> tuple[float, float]:
    import json

    from fastapi.testclient import TestClient

    from backtest.api.main import create_app
    from backtest.clock import utcnow
    from backtest.config import Settings
    from backtest.db.models import Job, ResultRecord, User
    from backtest.db.models import Session as SessionRow

    ui = result_dir.parents[1] / "ui-data"
    for name in ("app.db", "app.db-wal", "app.db-shm"):
        (ui / name).unlink(missing_ok=True)
    os.environ["DATA_DIR"] = str(ui)
    app = create_app(
        Settings(
            app_env="prod",
            data_dir=ui,
            public_url="http://127.0.0.1:9",
            oidc_issuer="",
        ),
        quote_client=Rows(),
    )
    now = utcnow()
    token = secrets.token_urlsafe(32)
    job_id = "year5m"
    factory = app.state.sessions
    db = factory()
    db.add(
        User(
            id="user",
            issuer="http://local",
            sub="alice",
            username="alice",
            email=None,
            display_name="Alice",
            role="user",
            created_at=now,
            last_login_at=now,
        )
    )
    db.flush()
    db.add(
        SessionRow(
            id_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id="user",
            id_token=None,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=8),
            user_agent=None,
            ip=None,
        )
    )
    db.flush()
    db.add(
        Job(
            id=job_id,
            owner_id="user",
            status="succeeded",
            stage="saving",
            attempt=1,
            max_attempts=2,
            request_json="{}",
            config_json="{}",
            label="year",
            strategy="buy_hold",
            symbol="US.SPY",
            period="5m",
            start_date="2024-01-02",
            end_date="2024-12-31",
            capital=25000,
            cancel_requested=0,
            created_at=now,
            started_at=now,
            finished_at=now,
            deleted_at=None,
        )
    )
    db.flush()
    db.add(
        ResultRecord(
            job_id=job_id,
            summary_json=(result_dir / "summary.json").read_text(encoding="utf-8"),
            dir=str(result_dir),
            size_bytes=None,
            created_at=now,
        )
    )
    db.commit()
    db.close()
    days = sorted(path.stem for path in (result_dir / "days").glob("*.json"))
    assert len(days) >= 2
    http = TestClient(app)
    http.cookies.set("bt_session", token)
    started = time.perf_counter()
    summary = http.get(f"/api/jobs/{job_id}/summary")
    overview = http.get(f"/api/jobs/{job_id}/overview")
    opened = http.get(f"/api/jobs/{job_id}/days/{days[-1]}")
    first_screen = time.perf_counter() - started
    assert summary.status_code == 200, summary.text
    assert overview.status_code == 200, overview.text
    assert opened.status_code == 200, opened.text
    assert json.loads(overview.text)
    switched_at = time.perf_counter()
    switched = http.get(f"/api/jobs/{job_id}/days/{days[0]}")
    day_switch = time.perf_counter() - switched_at
    assert switched.status_code == 200, switched.text
    assert switched.json()["date"] == days[0]
    assert switched.json()["bars"]
    return first_screen, day_switch


def main() -> None:
    configured = os.environ.get("PERF_DATA_DIR")
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    if configured:
        root = Path(configured)
        root.mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = tempfile.TemporaryDirectory(prefix="backtest-perf-")
        root = Path(temp_dir.name)
    try:
        _run_perf_suite(root)
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()


def _run_perf_suite(root: Path) -> None:
    engine = make_engine(f"sqlite:///{root / 'app.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    store = CoverageStore(session)
    client = Rows()
    five = sessions_between(date(2024, 1, 2), date(2024, 12, 31))
    daily = sessions_between(date(2006, 12, 4), date(2026, 11, 30))
    start_5m = five[0]
    end_5m = five[min(251, len(five) - 1)]
    _warm(root, store, client, "5m", start_5m, end_5m)
    five_s = _run_cached(root, store, client, "5m", start_5m, end_5m, "year5m")
    _warm(root, store, client, "1d", daily[0], daily[-1])
    daily_s = _run_cached(root, store, client, "1d", daily[0], daily[-1], "daily20y")
    session.commit()
    session.close()
    engine.dispose()
    payloads = [
        (str(root), "5m", start_5m.isoformat(), end_5m.isoformat(), f"c{index}")
        for index in range(5)
    ]
    started = time.perf_counter()
    with mp.get_context("spawn").Pool(5) as pool:
        samples = pool.map(_concurrent_job, payloads)
    concurrent = time.perf_counter() - started
    print(f"1y_5m_seconds={five_s}", flush=True)
    print(f"20y_1d_seconds={daily_s}", flush=True)
    print(f"five_concurrent_seconds={concurrent}", flush=True)
    print(f"five_concurrent_each={samples}", flush=True)
    first_screen, day_switch = _time_reads(root / "results" / "year5m")
    checks = {
        "1y_5m_seconds": five_s,
        "1y_5m_pass": five_s <= 60,
        "20y_1d_seconds": daily_s,
        "20y_1d_pass": daily_s <= 30,
        "five_concurrent_seconds": concurrent,
        "five_concurrent_each": samples,
        "five_concurrent_pass": concurrent <= 300 and max(samples) <= 300,
        "first_screen_seconds": first_screen,
        "first_screen_pass": first_screen <= 2,
        "day_switch_seconds": day_switch,
        "day_switch_pass": day_switch <= 0.5,
    }
    for key, value in checks.items():
        print(f"{key}={value}", flush=True)


if __name__ == "__main__":
    main()
