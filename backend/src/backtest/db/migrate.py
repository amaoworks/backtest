from pathlib import Path

from alembic import command
from alembic.config import Config


def upgrade_database(url: str) -> None:
    location = Path(__file__).resolve().parent / "migrations"
    config = Config()
    config.set_main_option("script_location", str(location))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
