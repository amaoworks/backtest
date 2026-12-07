"""Isolate cache coverage by source configuration.

Revision ID: 0006_cache_namespace
Revises: 0005_quote_sources
"""

import sqlalchemy as sa
from alembic import op

from backtest.db.base import Base
from backtest.db.models import CoverageSegment

revision = "0006_cache_namespace"
down_revision = "0005_quote_sources"
branch_labels = None
depends_on = None

_TABLE = CoverageSegment.__tablename__
_PK_COLUMNS = ("symbol", "period", "adjustment", "generation", "start_date")
_NAMING = {"pk": "pk_%(table_name)s"}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        Base.metadata.tables[_TABLE].create(bind)
        return
    if any(column["name"] == "namespace" for column in inspector.get_columns(_TABLE)):
        return
    pk = inspector.get_pk_constraint(_TABLE)["name"] or f"pk_{_TABLE}"
    with op.batch_alter_table(_TABLE, naming_convention=_NAMING) as batch:
        batch.add_column(
            sa.Column("namespace", sa.String(), nullable=False, server_default="futu")
        )
        batch.drop_constraint(pk, type_="primary")
        batch.create_primary_key(pk, ["namespace", *_PK_COLUMNS])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    coverage = sa.table(_TABLE, sa.column("namespace", sa.String()))
    op.execute(coverage.delete().where(coverage.c.namespace != "futu"))
    pk = inspector.get_pk_constraint(_TABLE)["name"] or f"pk_{_TABLE}"
    with op.batch_alter_table(_TABLE, naming_convention=_NAMING) as batch:
        batch.drop_constraint(pk, type_="primary")
        batch.drop_column("namespace")
        batch.create_primary_key(pk, list(_PK_COLUMNS))
