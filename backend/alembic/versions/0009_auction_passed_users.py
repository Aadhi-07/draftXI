"""Add passed_user_ids to draft_sessions.

Revision ID: 0009_auction_passed_users
Revises: 0008_auction_realtime
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_auction_passed_users"
down_revision = "0008_auction_realtime"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "draft_sessions",
        sa.Column(
            "passed_user_ids",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    op.drop_column("draft_sessions", "passed_user_ids")
