"""Add auction_role to players and auction_queue to draft_sessions.

Revision ID: 0010_auction_role_sets
Revises: 0009_auction_passed_users
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010_auction_role_sets"
down_revision = "0009_auction_passed_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "players",
        sa.Column("auction_role", sa.String(length=32), nullable=True),
    )
    op.create_index("ix_players_auction_role", "players", ["auction_role"])
    op.add_column(
        "draft_sessions",
        sa.Column(
            "auction_queue",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("draft_sessions", "auction_queue")
    op.drop_index("ix_players_auction_role", table_name="players")
    op.drop_column("players", "auction_role")
