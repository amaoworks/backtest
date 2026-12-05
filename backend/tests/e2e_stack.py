"""Start the OIDC test provider, API, and worker for the browser suite."""

import os
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
import yaml

from backtest.config import Settings
from backtest.jobs.worker import serve
from tests.api.oidc_provider import OidcProvider


def main(data: Path) -> None:
    os.environ["ENGINE"] = "reference"
    os.environ["DATA_DIR"] = str(data / "store")
    from backtest.api.main import create_app
    from tests.api.test_platform import RecordingQuote

    provider = OidcProvider()
    issuer = provider.start()
    allow = data / "allowlist.yaml"
    allow.write_text(
        yaml.safe_dump(
            {
                "issuer": issuer,
                "allowed_groups": ["backtest"],
                "users": [],
                "admins": [],
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        app_env="dev",
        data_dir=data / "store",
        public_url="http://127.0.0.1:4173",
        session_secret="e" * 32,
        oidc_issuer=issuer,
        oidc_client_id="backtest",
        oidc_client_secret="backtest-secret",
        allowlist_file=allow,
        engine="reference",
    )
    quote = RecordingQuote()
    app = create_app(settings, quote_client=quote)
    stop = threading.Event()
    worker = threading.Thread(target=serve, args=(settings, quote, stop), daemon=True)
    worker.start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
    finally:
        stop.set()
        worker.join(5)
        provider.stop()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="backtest-e2e-") as directory:
        main(Path(directory))
