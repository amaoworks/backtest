"""Treat stored Futu WebAPI time keys as bar ends.

Revision ID: 0008_futu_bar_end
Revises: 0007_strategy_plaza

Live 5-minute history uses the bar close as time_key. The previous default
labeled every bar five minutes late. Bump the config version so an existing
cache namespace does not merge those bars with the corrected ones.
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_futu_bar_end"
down_revision = "0007_strategy_plaza"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("futu_settings"):
        return
    op.execute(
        sa.text(
            "UPDATE futu_settings "
            "SET time_key_semantics = 'bar_end', version = version + 1 "
            "WHERE time_key_semantics = 'bar_start'"
        )
    )


def downgrade() -> None:
    return
