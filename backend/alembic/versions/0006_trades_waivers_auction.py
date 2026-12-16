"""Phase 7 schema: trade_offers, roster_moves, auction price on draft_picks

Revision ID: 0006_trades_waivers_auction
Revises: 0005_raw_stats_and_rookie
Create Date: 2026-12-16 23:47:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_trades_waivers_auction"
down_revision: Union[str, Sequence[str], None] = "0005_raw_stats_and_rookie"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("draft_picks", sa.Column("price", sa.Integer(), nullable=True))

    op.create_table(
        "trade_offers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("league_id", sa.Uuid(), nullable=False),
        sa.Column("proposer_team_id", sa.Uuid(), nullable=False),
        sa.Column("receiver_team_id", sa.Uuid(), nullable=False),
        sa.Column(
            "offered_player_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "requested_player_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("PENDING", "ACCEPTED", "REJECTED", "CANCELLED", name="trade_status"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["league_id"], ["leagues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposer_team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["receiver_team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_trade_offers_league_id"), "trade_offers", ["league_id"], unique=False)

    op.create_table(
        "roster_moves",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("league_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("add_player_id", sa.Uuid(), nullable=False),
        sa.Column("drop_player_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["add_player_id"], ["players.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["drop_player_id"], ["players.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["league_id"], ["leagues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_roster_moves_league_id"), "roster_moves", ["league_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_roster_moves_league_id"), table_name="roster_moves")
    op.drop_table("roster_moves")
    op.drop_index(op.f("ix_trade_offers_league_id"), table_name="trade_offers")
    op.drop_table("trade_offers")
    op.drop_column("draft_picks", "price")
    sa.Enum(name="trade_status").drop(op.get_bind(), checkfirst=True)
