"""Phase 6.1 schema: add raw_stats and is_rookie to player_ratings

Revision ID: 0005_raw_stats_and_rookie
Revises: 0004_league_season
Create Date: 2026-12-16 23:40:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_raw_stats_and_rookie"
down_revision: Union[str, Sequence[str], None] = "0004_league_season"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "player_ratings",
        sa.Column(
            "raw_stats",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
    )
    op.add_column(
        "player_ratings",
        sa.Column("is_rookie", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("player_ratings", "is_rookie")
    op.drop_column("player_ratings", "raw_stats")
