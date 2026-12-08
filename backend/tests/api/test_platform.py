import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from backtest.api.main import create_app
from backtest.clock import utcnow
from backtest.config import Settings
from backtest.data.calendar import sessions_between
from backtest.data.futu_client import Quota, SymbolInfo
from backtest.db.models import Job
from backtest.db.session import session_scope
from backtest.jobs.worker import serve
from tests.api.oidc_provider import OidcProvider

HEADERS = {"origin": "http://127.0.0.1", "x-requested-with": "backtest"}


def _use(base: str) -> None:
    HEADERS["origin"] = base


class RecordingQuote:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []
        self.rows: dict[date, list[dict[str, object]]] = {}

    def history_rows(
        self,
        code: str,
        start: date,
        end: date,
        period: str,
        adjustment: str,
        *,
        stop: threading.Event | None = None,
    ) -> list[dict[str, object]]:
        del stop
        self.calls.append((code, start, end, period, adjustment))
        found: list[dict[str, object]] = []
        for day in sessions_between(start, end):
            found.extend(self.rows.get(day, []))
        return found

    def quota(self, *, stop: threading.Event | None = None) -> Quota:
        del stop
        return Quota(1, 10, frozenset({"US.SPY"}))

    def symbol(self, code: str) -> SymbolInfo:
        return SymbolInfo(code, "SPDR", "ETF", "1993-01-29")

    def ensure_quota(
        self,
        code: str,
        known_symbols: set[str],
        *,
        stop: threading.Event | None = None,
    ) -> None:
        del code, known_symbols, stop


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tls(directory: Path) -> tuple[Path, Path]:
    cert = directory / "cert.pem"
    key = directory / "key.pem"
    if not cert.exists():
        subprocess.check_call(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-days",
                "1",
                "-nodes",
                "-subj",
                "/CN=127.0.0.1",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return cert, key


def _serve(
    app: FastAPI,
    port: int | None = None,
    cert: Path | None = None,
    key: Path | None = None,
) -> tuple[uvicorn.Server, str]:
    port = _free_port() if port is None else port
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        ssl_certfile=None if cert is None else str(cert),
        ssl_keyfile=None if key is None else str(key),
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            return server, f"http://127.0.0.1:{port}"
        time.sleep(0.05)
    raise RuntimeError("API did not start")


@pytest.fixture(scope="module")
def provider() -> Iterator[OidcProvider]:
    oidc = OidcProvider()
    oidc.start()
    yield oidc
    oidc.stop()


@pytest.fixture
def stack(tmp_path: Path, provider: OidcProvider, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENGINE", "reference")
    port = _free_port()
    cert, key = _tls(tmp_path)
    base = f"https://127.0.0.1:{port}"
    _use(base)
    quote = RecordingQuote()
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path / "data",
        public_url=base,
        session_secret="s" * 32,
        oidc_issuer=provider.issuer,
        oidc_client_id="backtest",
        oidc_client_secret="backtest-secret",
        engine="reference",
    )
    app = create_app(settings, quote_client=quote)
    server, _ = _serve(app, port, cert, key)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    client = httpx.Client(base_url=base, follow_redirects=True, verify=False)
    client.get("/api/health")
    worker.start()
    yield {
        "client": client,
        "provider": provider,
        "quote": quote,
        "settings": settings,
        "app": app,
        "stop": stop,
        "base": base,
        "server": server,
    }
    stop.set()
    worker.join(5)
    server.should_exit = True
    client.close()


def _login(
    stack: dict[str, object], sub: str = "alice", groups: list[str] | None = None
) -> httpx.Client:
    provider = stack["provider"]
    assert isinstance(provider, OidcProvider)
    provider.login_as(sub, groups=groups)
    client = httpx.Client(
        base_url=str(stack["base"]), follow_redirects=True, verify=False
    )
    response = client.get("/api/auth/login?next=/")
    stack["last_login"] = response
    return client


def _wait(client: httpx.Client, job_id: str, timeout: float = 30) -> dict[str, object]:
    deadline = time.time() + timeout
    body: dict[str, object] = {}
    while time.time() < deadline:
        body = client.get(f"/api/jobs/{job_id}").json()
        if body["status"] in {"succeeded", "failed", "canceled"}:
            return body
        time.sleep(0.1)
    raise AssertionError(body)


def _csv(days: list[date]) -> bytes:
    lines = ["date,open,high,low,close,volume"]
    for index, day in enumerate(days):
        price = 100 + index
        lines.append(
            f"{day.isoformat()},{price},{price + 1},{price - 1},{price + 0.5},10"
        )
    return ("\n".join(lines) + "\n").encode()


def _days() -> list[date]:
    return list(sessions_between(date(2024, 1, 2), date(2024, 1, 12)))[:4]


def test_login_cookie_and_user_without_groups(stack: dict[str, object]) -> None:
    client = _login(stack)
    response = stack["last_login"]
    assert isinstance(response, httpx.Response)
    cookies = [hop.headers.get("set-cookie", "") for hop in response.history]
    session_cookie = next(
        value for value in cookies if value.lower().startswith("bt_session=")
    )
    lowered = session_cookie.lower()
    assert "httponly" in lowered
    assert "secure" in lowered
    assert "samesite=lax" in lowered
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    bob = _login(stack, "bob", [])
    bob_profile = bob.get("/api/me")
    assert bob_profile.status_code == 200
    assert bob_profile.json()["username"] == "bob"
    assert bob_profile.json()["role"] == "user"
    assert bob.get("/api/admin/futu").status_code == 403
    client.close()
    bob.close()


def test_csrf_and_cross_user_404(stack: dict[str, object]) -> None:
    alice = _login(stack, "alice")
    days = _days()
    upload = alice.post(
        "/api/uploads",
        headers=HEADERS,
        files={"file": ("bars.csv", _csv(days), "text/csv")},
        data={
            "symbol": "US.SPY",
            "timezone": "America/New_York",
            "time_semantics": "bar_end",
            "adjustment": "none",
        },
    )
    assert upload.status_code == 200, upload.text
    missing = alice.post("/api/jobs", json={"label": "x"})
    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "CSRF_REJECTED"
    foreign = alice.post(
        "/api/jobs",
        headers={"origin": "https://evil.example", "x-requested-with": "backtest"},
        json={"label": "x"},
    )
    assert foreign.status_code == 403
    created = alice.post(
        "/api/jobs",
        headers=HEADERS,
        json={
            "label": "基线",
            "data": {"source": "upload", "upload_id": upload.json()["id"]},
            "start": days[0].isoformat(),
            "end": days[-1].isoformat(),
            "capital": 25000,
            "strategy": {"id": "buy_hold", "params": {}},
        },
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    finished = _wait(alice, job_id)
    assert finished["status"] == "succeeded", finished
    bob = _login(stack, "bob-peer")
    for path in (
        f"/api/jobs/{job_id}",
        f"/api/jobs/{job_id}/summary",
        f"/api/jobs/{job_id}/days/{days[0].isoformat()}",
        f"/api/jobs/{job_id}/export/trades.csv",
    ):
        response = bob.get(path)
        assert response.status_code == 404, path
    removed = bob.delete(f"/api/uploads/{upload.json()['id']}", headers=HEADERS)
    assert removed.status_code == 404
    alice.close()
    bob.close()


def test_rerun_matches_and_skips_futu(stack: dict[str, object]) -> None:
    client = _login(stack, "carol")
    quote = stack["quote"]
    assert isinstance(quote, RecordingQuote)
    before = len(quote.calls)
    days = _days()
    upload = client.post(
        "/api/uploads",
        headers=HEADERS,
        files={"file": ("bars.csv", _csv(days), "text/csv")},
        data={
            "symbol": "US.SPY",
            "timezone": "America/New_York",
            "time_semantics": "bar_end",
            "adjustment": "qfq",
        },
    )
    assert upload.status_code == 200, upload.text
    created = client.post(
        "/api/jobs",
        headers=HEADERS,
        json={
            "data": {"source": "upload", "upload_id": upload.json()["id"]},
            "start": days[0].isoformat(),
            "end": days[-1].isoformat(),
            "capital": 10000,
            "fee_bps": 1,
            "slippage_bps": 2,
            "strategy": {"id": "buy_hold", "params": {}},
        },
    )
    job_id = created.json()["id"]
    assert _wait(client, job_id)["status"] == "succeeded"
    original = _result(client, job_id)
    rerun = client.post(f"/api/jobs/{job_id}/rerun", headers=HEADERS)
    assert rerun.status_code == 202, rerun.text
    second = rerun.json()["id"]
    assert _wait(client, second)["status"] == "succeeded"
    again = _result(client, second)
    assert again["summary"] == original["summary"]
    assert again["days"] == original["days"]
    assert len(quote.calls) == before
    client.close()


def test_composite_catalog_preset_and_backtest_result(stack: dict[str, object]) -> None:
    with closing(_login(stack)) as client:
        catalog = client.get("/api/strategies")
        assert catalog.status_code == 200
        definition = next(item for item in catalog.json() if item["id"] == "composite")
        assert definition["name"] == "复合策略"
        assert definition["editor"] == "composite"
        assert definition["periods"] == ["1d", "5m"]
        schema = definition["params_schema"]
        assert schema["properties"]["version"]["const"] == 1
        assert schema["$defs"]["CompositeLeg"]["properties"]["strategy"]["$ref"] == (
            "#/$defs/LegStrategy"
        )
        leg_schema = schema["$defs"]["LegStrategy"]
        assert set(leg_schema["discriminator"]["mapping"]) == {
            "hold",
            "t_trade",
            "sma_cross",
            "rsi_reversion",
            "bollinger",
            "breakout",
            "rule_builder",
        }

        response = client.get("/api/openapi.json")
        assert response.status_code == 200
        components = response.json()["components"]["schemas"]
        assert components["CompositeParameters"]["properties"]["version"]["const"] == 1
        assert components["Strategy"]["discriminator"]["mapping"]["composite"] == (
            "#/components/schemas/Composite"
        )

        params = definition["default_params"]
        strategy = {"id": "composite", "params": params}
        body = {"name": "空头底仓和 T 腿", "period": "1d", "strategy": strategy}
        saved = client.post("/api/saved-strategies", headers=HEADERS, json=body)
        assert saved.status_code == 201, saved.text
        response = client.get("/api/saved-strategies")
        assert response.status_code == 200
        assert response.json()["items"] == [saved.json()]
        assert saved.json()["strategy_id"] == "composite"
        assert saved.json()["params"] == params

        days = _days()
        upload = client.post(
            "/api/uploads",
            headers=HEADERS,
            files={"file": ("voo.csv", _csv(days), "text/csv")},
            data={
                "symbol": "US.VOO",
                "timezone": "America/New_York",
                "time_semantics": "bar_end",
                "adjustment": "none",
            },
        )
        assert upload.status_code == 200, upload.text
        created = client.post(
            "/api/jobs",
            headers=HEADERS,
            json={
                "data": {"source": "upload", "upload_id": upload.json()["id"]},
                "start": days[0].isoformat(),
                "end": days[-1].isoformat(),
                "capital": 25_000,
                "strategy": strategy,
            },
        )
        assert created.status_code == 202, created.text
        job_id = created.json()["id"]
        finished = _wait(client, job_id)
        assert finished["status"] == "succeeded", finished
        result = client.get(f"/api/jobs/{job_id}/export/result.json").json()
        assert result["labelA"] == "A · 持有相同空头底仓"
        assert result["summary"]["legs"][0]["openPosition"]["quantity"] == -100
        assert result["summary"]["legs"][1]["fills"] >= 1
        response = client.get(f"/api/jobs/{job_id}/days/{days[1].isoformat()}")
        assert response.status_code == 200
        sleeve_events = response.json()["legEvents"]
        assert any(
            event["legId"] == "upside_t" and event["barIndex"] == 1
            for event in sleeve_events
        )

        params["legs"][1]["strategy"]["params"]["eod_flatten"] = True
        invalid = client.post("/api/saved-strategies", headers=HEADERS, json=body)
        assert invalid.status_code == 422


def test_limits_cancel_timeout_and_interrupt(
    tmp_path: Path, provider: OidcProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENGINE", "reference")
    monkeypatch.setenv("JOB_DELAY_SECONDS", "0")
    port = _free_port()
    cert, key = _tls(tmp_path)
    base = f"https://127.0.0.1:{port}"
    _use(base)
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path / "data",
        public_url=base,
        session_secret="s" * 32,
        oidc_issuer=provider.issuer,
        oidc_client_secret="backtest-secret",
        engine="reference",
        job_timeout_seconds=1,
    )
    quote = RecordingQuote()
    app = create_app(settings, quote_client=quote)
    _server, _ = _serve(app, port, cert, key)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    client = httpx.Client(base_url=base, follow_redirects=True, verify=False)
    client.get("/api/health")
    worker.start()
    stack = {"provider": provider, "app": app, "last_login": None, "base": base}
    user = _login(stack)
    days = _days()
    upload = user.post(
        "/api/uploads",
        headers=HEADERS,
        files={"file": ("bars.csv", _csv(days), "text/csv")},
        data={
            "symbol": "US.SPY",
            "timezone": "America/New_York",
            "time_semantics": "bar_end",
            "adjustment": "none",
        },
    )
    assert upload.status_code == 200, upload.text
    body = {
        "data": {"source": "upload", "upload_id": upload.json()["id"]},
        "start": days[0].isoformat(),
        "end": days[-1].isoformat(),
        "capital": 25000,
        "strategy": {"id": "buy_hold", "params": {}},
    }
    stop.set()
    worker.join(5)
    queued = []
    for _ in range(3):
        response = user.post("/api/jobs", headers=HEADERS, json=body)
        assert response.status_code == 202, response.text
        queued.append(response.json()["id"])
    overflow = user.post("/api/jobs", headers=HEADERS, json=body)
    assert overflow.status_code == 429
    assert overflow.json()["error"]["code"] == "QUEUE_FULL"
    for extra in range(19):
        added = user.post(
            "/api/uploads",
            headers=HEADERS,
            files={"file": (f"{extra}.csv", _csv(days[:1]), "text/csv")},
            data={
                "symbol": "US.SPY",
                "timezone": "America/New_York",
                "time_semantics": "bar_end",
                "adjustment": "none",
            },
        )
        assert added.status_code == 200, added.text
    too_many = user.post(
        "/api/uploads",
        headers=HEADERS,
        files={"file": ("last.csv", _csv(days[:1]), "text/csv")},
        data={
            "symbol": "US.SPY",
            "timezone": "America/New_York",
            "time_semantics": "bar_end",
            "adjustment": "none",
        },
    )
    assert too_many.status_code == 429
    for job_id in queued:
        assert (
            user.post(f"/api/jobs/{job_id}/cancel", headers=HEADERS).status_code == 200
        )

    monkeypatch.setenv("JOB_DELAY_SECONDS", "30")
    stop = threading.Event()
    settings.job_timeout_seconds = 1
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    running = user.post("/api/jobs", headers=HEADERS, json={**body, "label": "timeout"})
    assert running.status_code == 202, running.text
    timed = _wait(user, running.json()["id"], timeout=15)
    assert timed["status"] == "failed"
    error = timed["error"]
    assert isinstance(error, dict)
    assert error["code"] == "JOB_TIMEOUT"
    stop.set()
    worker.join(5)

    monkeypatch.setenv("JOB_DELAY_SECONDS", "30")
    settings.job_timeout_seconds = 30
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    cancel_job = user.post(
        "/api/jobs", headers=HEADERS, json={**body, "label": "cancel"}
    )
    assert cancel_job.status_code == 202, cancel_job.text
    cancel_id = cancel_job.json()["id"]
    _wait_status(user, cancel_id, "running")
    canceled = user.post(f"/api/jobs/{cancel_id}/cancel", headers=HEADERS)
    assert canceled.status_code == 200
    assert _wait(user, cancel_id)["status"] == "canceled"
    stop.set()
    worker.join(5)

    settings.job_timeout_seconds = 60
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    interrupted = user.post(
        "/api/jobs", headers=HEADERS, json={**body, "label": "interrupt"}
    )
    assert interrupted.status_code == 202, interrupted.text
    interrupt_id = interrupted.json()["id"]
    _wait_status(user, interrupt_id, "running")
    stop.set()
    worker.join(5)
    _age_heartbeat(app, interrupt_id)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    _wait_attempt(app, interrupt_id, 2)
    stop.set()
    worker.join(5)
    _age_heartbeat(app, interrupt_id)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    final = _wait(user, interrupt_id, timeout=10)
    assert final["status"] == "failed"
    error = final["error"]
    assert isinstance(error, dict)
    assert error["code"] == "INTERRUPTED"
    stop.set()
    worker.join(5)
    user.close()


def _result(client: httpx.Client, job_id: str) -> dict[str, object]:
    response = client.get(f"/api/jobs/{job_id}/export/result.json")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


@pytest.mark.parametrize("cancel", [False, True])
def test_slow_quote_does_not_block_the_worker(
    stack: dict[str, object], monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    quote = stack["quote"]
    settings = stack["settings"]
    assert isinstance(quote, RecordingQuote) and isinstance(settings, Settings)
    started = threading.Event()
    release = threading.Event()

    def delayed_quote(*_args: object, **_kwargs: object) -> list[dict[str, object]]:
        started.set()
        assert release.wait(30)
        return []

    monkeypatch.setattr(quote, "history_rows", delayed_quote)
    settings.job_timeout_seconds = 30 if cancel else 2
    days = _days()
    body = {
        "start": days[0].isoformat(),
        "end": days[-1].isoformat(),
        "capital": 25000,
        "strategy": {"id": "buy_hold", "params": {}},
    }
    try:
        with closing(_login(stack)) as user:
            response = user.post(
                "/api/jobs",
                headers=HEADERS,
                json={
                    **body,
                    "data": {"source": "futu", "symbol": "US.SPY", "period": "1d"},
                },
            )
            assert response.status_code == 202, response.text
            job_id = response.json()["id"]
            assert started.wait(5)
            if cancel:
                response = user.post(f"/api/jobs/{job_id}/cancel", headers=HEADERS)
                assert response.status_code == 200
            finished = _wait(user, job_id, timeout=5)
            if cancel:
                assert finished["status"] == "canceled"
            else:
                assert finished["status"] == "failed"
                assert isinstance(finished["error"], dict)
                assert finished["error"]["code"] == "JOB_TIMEOUT"

            settings.job_timeout_seconds = 20
            upload = user.post(
                "/api/uploads",
                headers=HEADERS,
                files={"file": ("bars.csv", _csv(days), "text/csv")},
                data={"symbol": "US.SPY"},
            )
            assert upload.status_code == 200, upload.text
            response = user.post(
                "/api/jobs",
                headers=HEADERS,
                json={
                    **body,
                    "data": {"source": "upload", "upload_id": upload.json()["id"]},
                },
            )
            assert response.status_code == 202, response.text
            assert (
                _wait(user, response.json()["id"], timeout=15)["status"] == "succeeded"
            )
    finally:
        release.set()


def _wait_status(client: httpx.Client, job_id: str, status: str) -> None:
    deadline = time.time() + 10
    while time.time() < deadline:
        if client.get(f"/api/jobs/{job_id}").json()["status"] == status:
            return
        time.sleep(0.05)
    raise AssertionError(client.get(f"/api/jobs/{job_id}").text)


def _wait_attempt(app: object, job_id: str, attempt: int) -> None:
    deadline = time.time() + 10
    while time.time() < deadline:
        with session_scope(app.state.sessions) as session:  # type: ignore[attr-defined]
            job = session.get(Job, job_id)
            if job is not None and job.attempt >= attempt and job.status == "running":
                return
        time.sleep(0.05)
    raise AssertionError(job_id)


def _age_heartbeat(app: object, job_id: str) -> None:
    with session_scope(app.state.sessions) as session:  # type: ignore[attr-defined]
        job = session.get(Job, job_id)
        assert job is not None
        job.heartbeat_at = utcnow() - timedelta(seconds=120)
        job.status = "running"


def test_immediate_restart_requeues_a_fresh_running_job(
    tmp_path: Path, provider: OidcProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENGINE", "reference")
    monkeypatch.setenv("JOB_DELAY_SECONDS", "30")
    port = _free_port()
    cert, key = _tls(tmp_path)
    base = f"https://127.0.0.1:{port}"
    _use(base)
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path / "data",
        public_url=base,
        session_secret="s" * 32,
        oidc_issuer=provider.issuer,
        oidc_client_secret="backtest-secret",
        engine="reference",
    )
    quote = RecordingQuote()
    app = create_app(settings, quote_client=quote)
    _server, _ = _serve(app, port, cert, key)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    user = _login({"provider": provider, "app": app, "last_login": None, "base": base})
    days = _days()
    upload = user.post(
        "/api/uploads",
        headers=HEADERS,
        files={"file": ("bars.csv", _csv(days), "text/csv")},
        data={
            "symbol": "US.SPY",
            "timezone": "America/New_York",
            "time_semantics": "bar_end",
            "adjustment": "none",
        },
    )
    assert upload.status_code == 200, upload.text
    created = user.post(
        "/api/jobs",
        headers=HEADERS,
        json={
            "data": {"source": "upload", "upload_id": upload.json()["id"]},
            "start": days[0].isoformat(),
            "end": days[-1].isoformat(),
            "capital": 25000,
            "strategy": {"id": "buy_hold", "params": {}},
        },
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    _wait_status(user, job_id, "running")
    stop.set()
    worker.join(5)
    stopped = user.get(f"/api/jobs/{job_id}").json()
    assert stopped["status"] == "running", stopped
    with session_scope(app.state.sessions) as session:
        job = session.get(Job, job_id)
        assert job is not None and job.heartbeat_at is not None
        age = (utcnow() - job.heartbeat_at).total_seconds()
    assert age < 30, age
    print(f"heartbeat_age_seconds={age}", flush=True)
    monkeypatch.setenv("JOB_DELAY_SECONDS", "0")
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    finished = _wait(user, job_id, timeout=30)
    assert finished["status"] == "succeeded", finished
    stop.set()
    worker.join(5)
    user.close()
    _server.should_exit = True


def test_futu_rerun_does_not_call_again(stack: dict[str, object]) -> None:
    client = _login(stack, "dave")
    quote = stack["quote"]
    assert isinstance(quote, RecordingQuote)
    days = _days()
    for day in days:
        quote.rows[day] = [
            {
                "time_key": day.isoformat(),
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100.5,
                "volume": 10,
            }
        ]
    created = client.post(
        "/api/jobs",
        headers=HEADERS,
        json={
            "data": {
                "source": "futu",
                "symbol": "US.SPY",
                "period": "1d",
                "adjustment": "qfq",
            },
            "start": days[0].isoformat(),
            "end": days[-1].isoformat(),
            "capital": 25000,
            "strategy": {"id": "buy_hold", "params": {}},
        },
    )
    assert created.status_code == 202, created.text
    job_id = created.json()["id"]
    assert _wait(client, job_id)["status"] == "succeeded"
    calls = len(quote.calls)
    assert calls >= 1
    rerun = client.post(f"/api/jobs/{job_id}/rerun", headers=HEADERS)
    assert _wait(client, rerun.json()["id"])["status"] == "succeeded"
    assert len(quote.calls) == calls
    symbol = client.get("/api/symbols/US.SPY")
    assert symbol.status_code == 200
    assert symbol.json()["name"] == "SPDR"
    client.close()


def test_global_queue_limit(tmp_path: Path, provider: OidcProvider) -> None:
    port = _free_port()
    cert, key = _tls(tmp_path)
    base = f"https://127.0.0.1:{port}"
    _use(base)
    settings = Settings(
        app_env="dev",
        data_dir=tmp_path / "data",
        public_url=base,
        session_secret="s" * 32,
        oidc_issuer=provider.issuer,
        oidc_client_secret="backtest-secret",
        max_active_jobs_per_user=30,
        max_queued_jobs=20,
    )
    app = create_app(settings, quote_client=RecordingQuote())
    _serve(app, port, cert, key)
    client = httpx.Client(base_url=base, follow_redirects=True, verify=False)
    client.get("/api/health")
    stack = {"provider": provider, "app": app, "base": base}
    user = _login(stack)
    days = _days()
    upload = user.post(
        "/api/uploads",
        headers=HEADERS,
        files={"file": ("bars.csv", _csv(days[:1]), "text/csv")},
        data={
            "symbol": "US.SPY",
            "timezone": "America/New_York",
            "time_semantics": "bar_end",
            "adjustment": "none",
        },
    )
    body = {
        "data": {"source": "upload", "upload_id": upload.json()["id"]},
        "start": days[0].isoformat(),
        "end": days[0].isoformat(),
        "capital": 25000,
        "strategy": {"id": "buy_hold", "params": {}},
    }
    first_id = ""
    for index in range(20):
        created = user.post("/api/jobs", headers=HEADERS, json=body)
        assert created.status_code == 202
        if index == 0:
            first_id = created.json()["id"]
    overflow = user.post("/api/jobs", headers=HEADERS, json=body)
    assert overflow.status_code == 429
    assert overflow.json()["error"]["code"] == "QUEUE_FULL"
    rerun_overflow = user.post(f"/api/jobs/{first_id}/rerun", headers=HEADERS)
    assert rerun_overflow.status_code == 429
    assert rerun_overflow.json()["error"]["code"] == "QUEUE_FULL"
    user.close()
    client.close()
