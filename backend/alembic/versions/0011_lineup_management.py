"""Add lineup_lock_at on fixtures and captain/vc/bowling_plan/status on lineups.

Revision ID: 0011_lineup_management
Revises: 0010_auction_role_sets
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_lineup_management"
down_revision = "0010_auction_role_sets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "fixtures",
        sa.Column("lineup_lock_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "lineups",
        sa.Column("league_id", sa.Uuid(), sa.ForeignKey("leagues.id", ondelete="CASCADE"), nullable=True),
    )
    op.add_column(
        "lineups",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
    )
    op.add_column("lineups", sa.Column("captain_id", sa.String(length=64), nullable=True))
    op.add_column("lineups", sa.Column("vice_captain_id", sa.String(length=64), nullable=True))
    op.add_column(
        "lineups",
        sa.Column(
            "bowling_plan",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )
    op.add_column(
        "lineups",
        sa.Column("status", sa.String(length=16), nullable=False, server_default="DRAFT"),
    )


def downgrade() -> None:
    op.drop_column("lineups", "status")
    op.drop_column("lineups", "bowling_plan")
    op.drop_column("lineups", "vice_captain_id")
    op.drop_column("lineups", "captain_id")
    op.drop_column("lineups", "user_id")
    op.drop_column("lineups", "league_id")
    op.drop_column("fixtures", "lineup_lock_at")
