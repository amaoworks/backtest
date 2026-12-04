"""Start the OIDC test provider, API, and worker for the browser suite."""

import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
import yaml

from backtest.api.main import create_app
from backtest.config import Settings
from backtest.jobs.worker import serve
from tests.api.oidc_provider import OidcProvider
from tests.api.test_platform import RecordingQuote


def main() -> None:
    os.environ["ENGINE"] = "reference"
    provider = OidcProvider()
    issuer = provider.start()
    root = Path(__file__).resolve().parents[1]
    data = root / ".e2e-data"
    if data.exists():
        for path in sorted(data.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            else:
                path.rmdir()
    data.mkdir(parents=True, exist_ok=True)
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
    threading.Thread(target=serve, args=(settings, quote, stop), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    main()
