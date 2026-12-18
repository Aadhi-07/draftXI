"""Add fixture reminder/reopen columns and league_audit_logs table.

Revision ID: 0015_manual_lineups_and_audit
Revises: 0014_player_image_and_category
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015_manual_lineups_and_audit"
down_revision = "0014_player_image_and_category"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "fixtures",
        sa.Column(
            "reminders_sent",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )
    op.add_column(
        "fixtures",
        sa.Column(
            "reopened_team_ids",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )
    op.create_table(
        "league_audit_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("league_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column(
            "details",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["league_id"], ["leagues.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_league_audit_logs_league_id", "league_audit_logs", ["league_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_league_audit_logs_league_id", table_name="league_audit_logs")
    op.drop_table("league_audit_logs")
    op.drop_column("fixtures", "reopened_team_ids")
    op.drop_column("fixtures", "reminders_sent")
