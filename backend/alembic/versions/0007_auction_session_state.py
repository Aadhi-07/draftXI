"""Phase 7.1 schema: auction state fields on draft_sessions

Revision ID: 0007_auction_session_state
Revises: 0006_trades_waivers_auction
Create Date: 2026-12-16 23:56:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_auction_session_state"
down_revision: Union[str, Sequence[str], None] = "0006_trades_waivers_auction"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "draft_sessions",
        sa.Column("nominator_idx", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("draft_sessions", sa.Column("nominated_player_id", sa.Uuid(), nullable=True))
    op.add_column(
        "draft_sessions",
        sa.Column("current_bid", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("draft_sessions", sa.Column("highest_bidder_team_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("draft_sessions", "highest_bidder_team_id")
    op.drop_column("draft_sessions", "current_bid")
    op.drop_column("draft_sessions", "nominated_player_id")
    op.drop_column("draft_sessions", "nominator_idx")
