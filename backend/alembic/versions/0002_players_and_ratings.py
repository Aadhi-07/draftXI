"""Phase 2 schema: players, player_external_ids, rating_snapshots, player_ratings

Revision ID: 0002_players_and_ratings
Revises: 0001_initial_schema
Create Date: 2026-12-16 23:16:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_players_and_ratings"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "players",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("batting_hand", sa.String(length=16), nullable=True),
        sa.Column("bowling_style", sa.String(length=64), nullable=True),
        sa.Column("bowling_type", sa.String(length=16), nullable=True),
        sa.Column("primary_role", sa.String(length=32), nullable=False),
        sa.Column("metadata_source", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_players_name"), "players", ["name"], unique=False)
    op.create_index(op.f("ix_players_primary_role"), "players", ["primary_role"], unique=False)

    op.create_table(
        "player_external_ids",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("player_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "external_id", name="uq_player_external_ids_source_ext"),
    )
    op.create_index(
        op.f("ix_player_external_ids_player_id"),
        "player_external_ids",
        ["player_id"],
        unique=False,
    )

    match_format_enum = postgresql.ENUM("T20", "ODI", "TEST", name="match_format", create_type=False)

    op.create_table(
        "rating_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("format", match_format_enum, nullable=False),
        sa.Column(
            "source_info",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("label", "format", name="uq_rating_snapshots_label_format"),
    )

    op.create_table(
        "player_ratings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("player_id", sa.Uuid(), nullable=False),
        sa.Column("format", match_format_enum, nullable=False),
        sa.Column("bat_power", sa.SmallInteger(), nullable=False),
        sa.Column("bat_tempo", sa.SmallInteger(), nullable=False),
        sa.Column("bat_consistency", sa.SmallInteger(), nullable=False),
        sa.Column("bat_anchor", sa.SmallInteger(), nullable=False),
        sa.Column("bat_vs_pace", sa.SmallInteger(), nullable=False),
        sa.Column("bat_vs_spin", sa.SmallInteger(), nullable=False),
        sa.Column("bat_clutch", sa.SmallInteger(), nullable=False),
        sa.Column("bowl_wicket_taking", sa.SmallInteger(), nullable=False),
        sa.Column("bowl_control", sa.SmallInteger(), nullable=False),
        sa.Column("bowl_powerplay", sa.SmallInteger(), nullable=False),
        sa.Column("bowl_death", sa.SmallInteger(), nullable=False),
        sa.Column("bowl_stamina", sa.SmallInteger(), nullable=False),
        sa.Column("bowling_type", sa.String(length=16), nullable=False),
        sa.Column("fielding", sa.SmallInteger(), nullable=False),
        sa.Column("keeping", sa.SmallInteger(), nullable=False),
        sa.Column("form", sa.SmallInteger(), nullable=False),
        sa.Column(
            "overall_by_role",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("primary_overall", sa.SmallInteger(), nullable=False),
        sa.Column("sample_balls_bat", sa.Integer(), nullable=False),
        sa.Column("sample_balls_bowl", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["rating_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "snapshot_id", "player_id", "format", name="uq_player_ratings_snap_player_fmt"
        ),
    )
    op.create_index(
        op.f("ix_player_ratings_player_id"), "player_ratings", ["player_id"], unique=False
    )
    op.create_index(
        op.f("ix_player_ratings_primary_overall"),
        "player_ratings",
        ["primary_overall"],
        unique=False,
    )
    op.create_index(
        op.f("ix_player_ratings_snapshot_id"), "player_ratings", ["snapshot_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_player_ratings_snapshot_id"), table_name="player_ratings")
    op.drop_index(op.f("ix_player_ratings_primary_overall"), table_name="player_ratings")
    op.drop_index(op.f("ix_player_ratings_player_id"), table_name="player_ratings")
    op.drop_table("player_ratings")
    op.drop_table("rating_snapshots")
    op.drop_index(op.f("ix_player_external_ids_player_id"), table_name="player_external_ids")
    op.drop_table("player_external_ids")
    op.drop_index(op.f("ix_players_primary_role"), table_name="players")
    op.drop_index(op.f("ix_players_name"), table_name="players")
    op.drop_table("players")
