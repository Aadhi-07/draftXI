"""Add country column to players.

Revision ID: 0013_player_country_and_fame
Revises: 0012_purse_and_done_users
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_player_country_and_fame"
down_revision = "0012_purse_and_done_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("players", sa.Column("country", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("players", "country")
