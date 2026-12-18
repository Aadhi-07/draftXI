import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    JSON,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SeasonStatus(str, enum.Enum):
    ROUND_ROBIN = "ROUND_ROBIN"
    PLAYOFFS = "PLAYOFFS"
    COMPLETED = "COMPLETED"


class FixtureStage(str, enum.Enum):
    LEAGUE = "LEAGUE"
    SEMI_1 = "SEMI_1"
    SEMI_2 = "SEMI_2"
    FINAL = "FINAL"


class FixtureStatus(str, enum.Enum):
    SCHEDULED = "SCHEDULED"
    LIVE = "LIVE"
    COMPLETED = "COMPLETED"


class Season(Base):
    __tablename__ = "seasons"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    league_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leagues.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    status: Mapped[SeasonStatus] = mapped_column(
        Enum(SeasonStatus, name="season_status"), nullable=False, default=SeasonStatus.ROUND_ROBIN
    )
    champion_team_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("league_teams.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    fixtures: Mapped[list["Fixture"]] = relationship(
        "Fixture", back_populates="season", cascade="all, delete-orphan"
    )


class Fixture(Base):
    __tablename__ = "fixtures"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    season_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("seasons.id", ondelete="CASCADE"), nullable=False, index=True
    )
    round_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    stage: Mapped[FixtureStage] = mapped_column(
        Enum(FixtureStage, name="fixture_stage"), nullable=False, default=FixtureStage.LEAGUE
    )
    home_team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("league_teams.id", ondelete="CASCADE"), nullable=False
    )
    away_team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("league_teams.id", ondelete="CASCADE"), nullable=False
    )
    pitch_type: Mapped[str] = mapped_column(String(16), nullable=False, default="flat")
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lineup_lock_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[FixtureStatus] = mapped_column(
        Enum(FixtureStatus, name="fixture_status"), nullable=False, default=FixtureStatus.SCHEDULED
    )
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    winner_team_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("league_teams.id", ondelete="SET NULL"), nullable=True
    )
    result_summary: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scorecard: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    reminders_sent: Mapped[list[int] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    reopened_team_ids: Mapped[list[str] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )

    season: Mapped["Season"] = relationship("Season", back_populates="fixtures")
    lineups: Mapped[list["Lineup"]] = relationship(
        "Lineup", back_populates="fixture", cascade="all, delete-orphan"
    )
    ball_events: Mapped[list["MatchBallEvent"]] = relationship(
        "MatchBallEvent", back_populates="fixture", cascade="all, delete-orphan"
    )


class Lineup(Base):
    __tablename__ = "lineups"
    __table_args__ = (
        UniqueConstraint("fixture_id", "team_id", name="uq_lineups_fixture_team"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    league_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("leagues.id", ondelete="CASCADE"), nullable=True, index=True
    )
    fixture_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("fixtures.id", ondelete="CASCADE"), nullable=False, index=True
    )
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("league_teams.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    player_ids: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    bowler_indices: Mapped[list[int]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    captain_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vice_captain_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bowling_plan: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    fixture: Mapped["Fixture"] = relationship("Fixture", back_populates="lineups")


class MatchBallEvent(Base):
    __tablename__ = "match_ball_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    fixture_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("fixtures.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    innings: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    over: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    ball_in_over: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    phase: Mapped[str] = mapped_column(String(16), nullable=False)
    batter_name: Mapped[str] = mapped_column(String(120), nullable=False)
    bowler_name: Mapped[str] = mapped_column(String(120), nullable=False)
    outcome: Mapped[str] = mapped_column(String(8), nullable=False)
    runs_batter: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    runs_extras: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_wicket: Mapped[bool] = mapped_column(Boolean, nullable=False)
    wicket_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    total_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    total_wickets: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    fixture: Mapped["Fixture"] = relationship("Fixture", back_populates="ball_events")


class LeagueAuditLog(Base):
    __tablename__ = "league_audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    league_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leagues.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
