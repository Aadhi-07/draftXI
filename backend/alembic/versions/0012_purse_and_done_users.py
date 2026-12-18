"""Add done_user_ids to draft_sessions.

Revision ID: 0012_purse_and_done_users
Revises: 0011_lineup_management
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012_purse_and_done_users"
down_revision = "0011_lineup_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "draft_sessions",
        sa.Column(
            "done_user_ids",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    op.drop_column("draft_sessions", "done_user_ids")
