"""Phase 5 schema: seasons, fixtures, lineups, match_ball_events

Revision ID: 0004_league_season
Revises: 0003_draft_room
Create Date: 2026-12-16 23:31:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_league_season"
down_revision: Union[str, Sequence[str], None] = "0003_draft_room"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "seasons",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("league_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("ROUND_ROBIN", "PLAYOFFS", "COMPLETED", name="season_status"),
            nullable=False,
        ),
        sa.Column("champion_team_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["champion_team_id"], ["league_teams.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["league_id"], ["leagues.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("league_id"),
    )

    op.create_table(
        "fixtures",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("season_id", sa.Uuid(), nullable=False),
        sa.Column("round_number", sa.SmallInteger(), nullable=False),
        sa.Column(
            "stage",
            sa.Enum("LEAGUE", "SEMI_1", "SEMI_2", "FINAL", name="fixture_stage"),
            nullable=False,
        ),
        sa.Column("home_team_id", sa.Uuid(), nullable=False),
        sa.Column("away_team_id", sa.Uuid(), nullable=False),
        sa.Column("pitch_type", sa.String(length=16), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "status",
            sa.Enum("SCHEDULED", "LIVE", "COMPLETED", name="fixture_status"),
            nullable=False,
        ),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("winner_team_id", sa.Uuid(), nullable=True),
        sa.Column("result_summary", sa.String(length=200), nullable=True),
        sa.Column(
            "scorecard",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["away_team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["home_team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["season_id"], ["seasons.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["winner_team_id"], ["league_teams.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_fixtures_season_id"), "fixtures", ["season_id"], unique=False)

    op.create_table(
        "lineups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("fixture_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column(
            "player_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "bowler_indices",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("is_locked", sa.Boolean(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["fixture_id"], ["fixtures.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["league_teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fixture_id", "team_id", name="uq_lineups_fixture_team"),
    )
    op.create_index(op.f("ix_lineups_fixture_id"), "lineups", ["fixture_id"], unique=False)

    op.create_table(
        "match_ball_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("fixture_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("innings", sa.SmallInteger(), nullable=False),
        sa.Column("over", sa.SmallInteger(), nullable=False),
        sa.Column("ball_in_over", sa.SmallInteger(), nullable=False),
        sa.Column("phase", sa.String(length=16), nullable=False),
        sa.Column("batter_name", sa.String(length=120), nullable=False),
        sa.Column("bowler_name", sa.String(length=120), nullable=False),
        sa.Column("outcome", sa.String(length=8), nullable=False),
        sa.Column("runs_batter", sa.SmallInteger(), nullable=False),
        sa.Column("runs_extras", sa.SmallInteger(), nullable=False),
        sa.Column("is_wicket", sa.Boolean(), nullable=False),
        sa.Column("wicket_kind", sa.String(length=32), nullable=True),
        sa.Column("total_score", sa.SmallInteger(), nullable=False),
        sa.Column("total_wickets", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(["fixture_id"], ["fixtures.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_match_ball_events_fixture_id"), "match_ball_events", ["fixture_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_match_ball_events_fixture_id"), table_name="match_ball_events")
    op.drop_table("match_ball_events")
    op.drop_index(op.f("ix_lineups_fixture_id"), table_name="lineups")
    op.drop_table("lineups")
    op.drop_index(op.f("ix_fixtures_season_id"), table_name="fixtures")
    op.drop_table("fixtures")
    op.drop_table("seasons")
    sa.Enum(name="fixture_status").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="fixture_stage").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="season_status").drop(op.get_bind(), checkfirst=True)
