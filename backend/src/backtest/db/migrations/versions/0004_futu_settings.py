"""add futu_settings table for web-managed Futu WebAPI configuration

Revision ID: 0004_futu_settings
Revises: 0003_worker_futu_status
Create Date: 2026-12-06
"""

from alembic import op

from backtest.db import models  # noqa: F401
from backtest.db.base import Base

revision = "0004_futu_settings"
down_revision = "0003_worker_futu_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = [Base.metadata.tables["futu_settings"]]
    Base.metadata.create_all(bind=bind, tables=tables, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    tables = [Base.metadata.tables["futu_settings"]]
    Base.metadata.drop_all(bind=bind, tables=tables, checkfirst=True)
