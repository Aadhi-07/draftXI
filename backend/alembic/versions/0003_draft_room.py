"""Phase 4 schema: draft_sessions, draft_picks, draft_chat_messages

Revision ID: 0003_draft_room
Revises: 0002_players_and_ratings
Create Date: 2026-12-16 23:27:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_draft_room"
down_revision: Union[str, Sequence[str], None] = "0002_players_and_ratings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "draft_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("league_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("ACTIVE", "PAUSED", "COMPLETED", name="draft_status"),
            nullable=False,
        ),
        sa.Column("current_pick_number", sa.Integer(), nullable=False),
        sa.Column("total_picks", sa.Integer(), nullable=False),
        sa.Column("pick_timer_seconds", sa.SmallInteger(), nullable=False),
        sa.Column("pick_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_remaining_seconds", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["league_id"], ["leagues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["rating_snapshots.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("league_id"),
    )

    op.create_table(
        "draft_picks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("pick_number", sa.Integer(), nullable=False),
        sa.Column("round_number", sa.SmallInteger(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("player_id", sa.Uuid(), nullable=False),
        sa.Column("is_auto_pick", sa.Boolean(), nullable=False),
        sa.Column(
            "picked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["session_id"], ["draft_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "pick_number", name="uq_draft_picks_session_pick_num"),
        sa.UniqueConstraint("session_id", "player_id", name="uq_draft_picks_session_player"),
    )
    op.create_index(op.f("ix_draft_picks_session_id"), "draft_picks", ["session_id"], unique=False)
    op.create_index(op.f("ix_draft_picks_team_id"), "draft_picks", ["team_id"], unique=False)

    op.create_table(
        "draft_chat_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["session_id"], ["draft_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_draft_chat_messages_session_id"),
        "draft_chat_messages",
        ["session_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_draft_chat_messages_session_id"), table_name="draft_chat_messages")
    op.drop_table("draft_chat_messages")
    op.drop_index(op.f("ix_draft_picks_team_id"), table_name="draft_picks")
    op.drop_index(op.f("ix_draft_picks_session_id"), table_name="draft_picks")
    op.drop_table("draft_picks")
    op.drop_table("draft_sessions")
    sa.Enum(name="draft_status").drop(op.get_bind(), checkfirst=True)
