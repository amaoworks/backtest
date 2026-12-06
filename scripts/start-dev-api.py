"""Run the development API and worker with the configured YPASS provider."""

import os
import sys
import threading
from urllib.parse import urlsplit


def configured_public_url() -> str:
    if not os.environ.get("OIDC_ISSUER", "").strip():
        return ""

    web_port = os.environ["BACKTEST_DEV_WEB_PORT"]
    url = (os.environ.get("PUBLIC_URL") or f"http://127.0.0.1:{web_port}").rstrip("/")
    try:
        origin = urlsplit(url)
        port = origin.port
    except ValueError:
        raise SystemExit("PUBLIC_URL 必须是有效的 HTTP(S) 站点地址。") from None
    if (
        origin.scheme not in {"http", "https"}
        or not origin.hostname
        or origin.username is not None
        or origin.path
        or origin.query
        or origin.fragment
        or port == 0
    ):
        raise SystemExit(
            "PUBLIC_URL 必须是 HTTP(S) 站点地址，例如 https://backtest.example.com。"
        )
    return f"{origin.scheme}://{origin.netloc}"


def serve_dev_api() -> int:
    os.environ["APP_ENV"] = "dev"
    if not os.environ.get("DATA_DIR"):
        os.environ["DATA_DIR"] = "./data.local"

    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            "backtest.api.main:app",
            host="127.0.0.1",
            port=int(os.environ["BACKTEST_DEV_API_PORT"]),
            access_log=False,
        )
    )
    with server.config.bind_socket() as listener:
        # Importing the app prepares the database before the worker starts.
        from backtest.api.main import app
        from backtest.data.futu_client import FutuQuoteClient
        from backtest.jobs.worker import serve

        settings = app.state.settings
        client = FutuQuoteClient(
            api_base=settings.futu_api_base,
            api_key=settings.futu_api_key,
            private_key_pem=settings.futu_api_private_key,
            private_key_file=settings.futu_api_private_key_file,
            sign_alg=settings.futu_api_sign_alg,
            rate_limit=settings.futu_rate_limit_per_30s,
        )
        stop = threading.Event()
        failed = threading.Event()

        def run_worker() -> None:
            try:
                serve(settings, client, stop)
            except Exception:
                failed.set()
                server.should_exit = True
                raise

        worker = threading.Thread(
            target=run_worker, name="backtest-worker", daemon=True
        )
        worker.start()
        try:
            server.run(sockets=[listener])
        finally:
            stop.set()
            worker.join(timeout=5)
    return int(failed.is_set())


if __name__ == "__main__":
    if sys.argv[1:] == ["--public-url"]:
        print(configured_public_url())
    else:
        raise SystemExit(serve_dev_api())
