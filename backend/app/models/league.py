import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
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


class MatchFormat(str, enum.Enum):
    T20 = "T20"
    ODI = "ODI"
    TEST = "TEST"


class LeagueStatus(str, enum.Enum):
    LOBBY = "LOBBY"
    DRAFTING = "DRAFTING"
    IN_SEASON = "IN_SEASON"
    COMPLETED = "COMPLETED"


DEFAULT_LEAGUE_RULES: dict[str, Any] = {
    "squad_size": 15,
    "role_minimums": {
        "opener": 2,
        "wk": 1,
        "all_rounder": 2,
        "pace": 3,
        "spin": 2,
    },
    "pick_timer_seconds": 60,
    "draft_type": "snake",
}


class League(Base):
    __tablename__ = "leagues"
    __table_args__ = (
        CheckConstraint("max_teams >= 4 AND max_teams <= 10", name="ck_leagues_max_teams_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    invite_code: Mapped[str] = mapped_column(String(12), unique=True, nullable=False, index=True)
    commissioner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    format: Mapped[MatchFormat] = mapped_column(
        Enum(MatchFormat, name="match_format"), nullable=False, default=MatchFormat.T20
    )
    status: Mapped[LeagueStatus] = mapped_column(
        Enum(LeagueStatus, name="league_status"), nullable=False, default=LeagueStatus.LOBBY
    )
    max_teams: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=8)
    rules: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=lambda: dict(DEFAULT_LEAGUE_RULES),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    commissioner: Mapped["User"] = relationship("User", back_populates="commissioned_leagues")
    teams: Mapped[list["LeagueTeam"]] = relationship(
        "LeagueTeam", back_populates="league", cascade="all, delete-orphan"
    )


class LeagueTeam(Base):
    __tablename__ = "league_teams"
    __table_args__ = (UniqueConstraint("league_id", "user_id", name="uq_league_teams_league_user"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    league_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leagues.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    team_name: Mapped[str] = mapped_column(String(80), nullable=False)
    draft_position: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    is_kicked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    league: Mapped["League"] = relationship("League", back_populates="teams")
    user: Mapped["User"] = relationship("User", back_populates="teams")
