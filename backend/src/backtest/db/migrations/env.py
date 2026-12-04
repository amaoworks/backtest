from alembic import context
from sqlalchemy import engine_from_config, pool

from backtest.db import models  # noqa: F401
from backtest.db.base import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    section = {"sqlalchemy.url": config.get_main_option("sqlalchemy.url")}
    connectable = engine_from_config(
        section, prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not used")
run_migrations_online()
