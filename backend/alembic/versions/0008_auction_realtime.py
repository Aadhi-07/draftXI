"""Phase 8 schema: unsold_player_ids on draft_sessions

Revision ID: 0008_auction_realtime
Revises: 0007_auction_session_state
Create Date: 2026-12-17 10:55:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_auction_realtime"
down_revision: Union[str, Sequence[str], None] = "0007_auction_session_state"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "draft_sessions",
        sa.Column(
            "unsold_player_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    op.drop_column("draft_sessions", "unsold_player_ids")
