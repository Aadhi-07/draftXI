"""Add image_url and player_category columns to players.

Revision ID: 0014_player_image_and_category
Revises: 0013_player_country_and_fame
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op

revision = "0014_player_image_and_category"
down_revision = "0013_player_country_and_fame"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("players", sa.Column("image_url", sa.String(length=512), nullable=True))
    op.add_column("players", sa.Column("player_category", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("players", "player_category")
    op.drop_column("players", "image_url")
