"""Initial Phase 1 schema: users, leagues, league_teams

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-16 23:05:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.create_index(op.f("ix_users_username"), "users", ["username"], unique=True)

    op.create_table(
        "leagues",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("invite_code", sa.String(length=12), nullable=False),
        sa.Column("commissioner_id", sa.Uuid(), nullable=False),
        sa.Column(
            "format",
            sa.Enum("T20", "ODI", "TEST", name="match_format"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("LOBBY", "DRAFTING", "IN_SEASON", "COMPLETED", name="league_status"),
            nullable=False,
        ),
        sa.Column("max_teams", sa.SmallInteger(), nullable=False),
        sa.Column(
            "rules",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("max_teams >= 4 AND max_teams <= 10", name="ck_leagues_max_teams_range"),
        sa.ForeignKeyConstraint(["commissioner_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_leagues_invite_code"), "leagues", ["invite_code"], unique=True)

    op.create_table(
        "league_teams",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("league_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("team_name", sa.String(length=80), nullable=False),
        sa.Column("draft_position", sa.SmallInteger(), nullable=True),
        sa.Column("is_kicked", sa.Boolean(), nullable=False),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["league_id"], ["leagues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("league_id", "user_id", name="uq_league_teams_league_user"),
    )
    op.create_index(op.f("ix_league_teams_league_id"), "league_teams", ["league_id"], unique=False)
    op.create_index(op.f("ix_league_teams_user_id"), "league_teams", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_league_teams_user_id"), table_name="league_teams")
    op.drop_index(op.f("ix_league_teams_league_id"), table_name="league_teams")
    op.drop_table("league_teams")
    op.drop_index(op.f("ix_leagues_invite_code"), table_name="leagues")
    op.drop_table("leagues")
    op.drop_index(op.f("ix_users_username"), table_name="users")
    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.drop_table("users")
    sa.Enum(name="league_status").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="match_format").drop(op.get_bind(), checkfirst=True)
