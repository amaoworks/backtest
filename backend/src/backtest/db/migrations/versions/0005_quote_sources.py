"""add Massive, Tiingo, and quote policy settings

Revision ID: 0005_quote_sources
Revises: 0004_futu_settings
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

from backtest.db import models  # noqa: F401
from backtest.db.base import Base

revision = "0005_quote_sources"
down_revision = "0004_futu_settings"
branch_labels = None
depends_on = None

_TABLES = ("massive_settings", "tiingo_settings", "quote_policy")
_WORKER_COLUMNS = (
    ("massive_status", sa.String()),
    ("massive_detail", sa.String()),
    ("massive_checked_at", sa.DateTime()),
    ("tiingo_status", sa.String()),
    ("tiingo_detail", sa.String()),
    ("tiingo_checked_at", sa.DateTime()),
)


def upgrade() -> None:
    bind = op.get_bind()
    tables = [Base.metadata.tables[name] for name in _TABLES]
    Base.metadata.create_all(bind=bind, tables=tables, checkfirst=True)
    columns = {col["name"] for col in sa.inspect(bind).get_columns("workers")}
    missing = [item for item in _WORKER_COLUMNS if item[0] not in columns]
    if not missing:
        return
    with op.batch_alter_table("workers") as batch_op:
        for name, type_ in missing:
            batch_op.add_column(sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {col["name"] for col in sa.inspect(bind).get_columns("workers")}
    present = [name for name, _type in _WORKER_COLUMNS if name in columns]
    if present:
        with op.batch_alter_table("workers") as batch_op:
            for name in present:
                batch_op.drop_column(name)
    tables = [Base.metadata.tables[name] for name in _TABLES]
    Base.metadata.drop_all(bind=bind, tables=tables, checkfirst=True)
