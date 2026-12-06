"""rename worker opend columns to futu and add futu_detail

Revision ID: 0003_worker_futu_status
Revises: 0002_watchlist_strategies
Create Date: 2026-12-06
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_worker_futu_status"
down_revision = "0002_watchlist_strategies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {col["name"] for col in sa.inspect(bind).get_columns("workers")}
    needs_status = "futu_status" not in columns
    needs_checked = "futu_checked_at" not in columns
    needs_detail = "futu_detail" not in columns
    if not (needs_status or needs_checked or needs_detail):
        return
    with op.batch_alter_table("workers") as batch_op:
        if needs_status:
            if "opend_status" in columns:
                batch_op.alter_column("opend_status", new_column_name="futu_status")
            else:
                batch_op.add_column(
                    sa.Column("futu_status", sa.String(), nullable=True)
                )
        if needs_checked:
            if "opend_checked_at" in columns:
                batch_op.alter_column(
                    "opend_checked_at", new_column_name="futu_checked_at"
                )
            else:
                batch_op.add_column(
                    sa.Column("futu_checked_at", sa.DateTime(), nullable=True)
                )
        if needs_detail:
            batch_op.add_column(sa.Column("futu_detail", sa.String(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {col["name"] for col in sa.inspect(bind).get_columns("workers")}
    has_detail = "futu_detail" in columns
    rename_checked = "futu_checked_at" in columns and "opend_checked_at" not in columns
    rename_status = "futu_status" in columns and "opend_status" not in columns
    if not (has_detail or rename_checked or rename_status):
        return
    with op.batch_alter_table("workers") as batch_op:
        if has_detail:
            batch_op.drop_column("futu_detail")
        if rename_checked:
            batch_op.alter_column("futu_checked_at", new_column_name="opend_checked_at")
        if rename_status:
            batch_op.alter_column("futu_status", new_column_name="opend_status")
