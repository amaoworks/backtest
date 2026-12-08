"""Add shared strategy snapshots and preset import provenance.

Revision ID: 0007_strategy_plaza
Revises: 0006_cache_namespace
"""

import sqlalchemy as sa
from alembic import op

from backtest.db import models  # noqa: F401
from backtest.db.base import Base

revision = "0007_strategy_plaza"
down_revision = "0006_cache_namespace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(
        bind=bind, tables=[Base.metadata.tables["shared_strategies"]], checkfirst=True
    )
    inspector = sa.inspect(bind)
    if not inspector.has_table("saved_strategies"):
        Base.metadata.create_all(
            bind=bind,
            tables=[Base.metadata.tables["saved_strategies"]],
            checkfirst=True,
        )
        return
    columns = {column["name"] for column in inspector.get_columns("saved_strategies")}
    if "imported_from_id" not in columns:
        with op.batch_alter_table("saved_strategies") as batch_op:
            batch_op.add_column(
                sa.Column("imported_from_id", sa.String(), nullable=True)
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("saved_strategies"):
        columns = {
            column["name"] for column in inspector.get_columns("saved_strategies")
        }
        if "imported_from_id" in columns:
            with op.batch_alter_table("saved_strategies") as batch_op:
                batch_op.drop_column("imported_from_id")
    Base.metadata.drop_all(
        bind=bind, tables=[Base.metadata.tables["shared_strategies"]], checkfirst=True
    )
