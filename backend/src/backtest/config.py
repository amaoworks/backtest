from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    app_env: Literal["dev", "prod"] = "prod"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    engine: Literal["nautilus", "reference"] = "nautilus"
    public_url: str = "http://127.0.0.1:8080"
    data_dir: Path = Path("/data")
    session_secret: str = Field(default="", repr=False)
    oidc_issuer: str = ""
    oidc_client_id: str = "backtest"
    oidc_client_secret: str = Field(default="", repr=False)
    oidc_admin_groups: str = ""
    config_encryption_key: str = Field(default="", repr=False)
    futu_api_base: str = "https://webapi.futunn.com"
    futu_api_key: str = Field(default="", repr=False)
    futu_api_private_key: str = Field(default="", repr=False)
    futu_api_private_key_file: str = ""
    futu_api_sign_alg: Literal["Ed25519", "RSA-SHA256"] = "Ed25519"
    futu_rate_limit_per_30s: int = 40
    futu_time_key_semantics: Literal["bar_start", "bar_end"] = "bar_start"
    massive_api_base: str = "https://api.massive.com"
    massive_api_key: str = Field(default="", repr=False)
    massive_rate_limit_per_minute: int = 5
    tiingo_api_base: str = "https://api.tiingo.com"
    tiingo_api_token: str = Field(default="", repr=False)
    tiingo_rate_limit_per_hour: int = 50
    quote_source_priority: str = "futu,massive,tiingo"
    job_timeout_seconds: int = 600
    max_active_jobs_per_user: int = 3
    max_queued_jobs: int = 20
    max_uploads_per_user: int = 20
    max_range_5m_days: int = 366
    max_range_1d_days: int = 7300
    database_url: str = ""
    app_version: str = "0.2.3"

    def sqlite_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.data_dir / 'app.db'}"

    def admin_groups(self) -> frozenset[str]:
        return frozenset(
            item.strip() for item in self.oidc_admin_groups.split(",") if item.strip()
        )


def load_settings() -> Settings:
    return Settings()
