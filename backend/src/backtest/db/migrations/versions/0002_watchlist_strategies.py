"""add user_symbols and saved_strategies tables

Revision ID: 0002_watchlist_strategies
Revises: 0001_initial
Create Date: 2026-12-05
"""

from alembic import op

from backtest.db import models  # noqa: F401
from backtest.db.base import Base

revision = "0002_watchlist_strategies"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = [
        Base.metadata.tables["user_symbols"],
        Base.metadata.tables["saved_strategies"],
    ]
    Base.metadata.create_all(bind=bind, tables=tables, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    tables = [
        Base.metadata.tables["saved_strategies"],
        Base.metadata.tables["user_symbols"],
    ]
    Base.metadata.drop_all(bind=bind, tables=tables, checkfirst=True)
