import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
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
from app.models.league import MatchFormat


class Player(Base):
    __tablename__ = "players"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    country: Mapped[str | None] = mapped_column(String(64), nullable=True)
    batting_hand: Mapped[str | None] = mapped_column(String(16), nullable=True)
    bowling_style: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bowling_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    primary_role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    auction_role: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    player_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_source: Mapped[str] = mapped_column(
        String(64), nullable=False, default="cricsheet_inferred"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    external_ids: Mapped[list["PlayerExternalId"]] = relationship(
        "PlayerExternalId", back_populates="player", cascade="all, delete-orphan"
    )
    ratings: Mapped[list["PlayerRating"]] = relationship(
        "PlayerRating", back_populates="player", cascade="all, delete-orphan"
    )


class PlayerExternalId(Base):
    __tablename__ = "player_external_ids"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_player_external_ids_source_ext"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    player_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)

    player: Mapped["Player"] = relationship("Player", back_populates="external_ids")


class RatingSnapshot(Base):
    __tablename__ = "rating_snapshots"
    __table_args__ = (
        UniqueConstraint("label", "format", name="uq_rating_snapshots_label_format"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    format: Mapped[MatchFormat] = mapped_column(
        Enum(MatchFormat, name="match_format", create_type=False), nullable=False
    )
    source_info: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    ratings: Mapped[list["PlayerRating"]] = relationship(
        "PlayerRating", back_populates="snapshot", cascade="all, delete-orphan"
    )


class PlayerRating(Base):
    __tablename__ = "player_ratings"
    __table_args__ = (
        UniqueConstraint(
            "snapshot_id", "player_id", "format", name="uq_player_ratings_snap_player_fmt"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rating_snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    player_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("players.id", ondelete="CASCADE"), nullable=False, index=True
    )
    format: Mapped[MatchFormat] = mapped_column(
        Enum(MatchFormat, name="match_format", create_type=False), nullable=False
    )

    # Batting attributes (0-99)
    bat_power: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bat_tempo: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bat_consistency: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bat_anchor: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bat_vs_pace: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bat_vs_spin: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bat_clutch: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)

    # Bowling attributes (0-99)
    bowl_wicket_taking: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bowl_control: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bowl_powerplay: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bowl_death: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bowl_stamina: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    bowling_type: Mapped[str] = mapped_column(String(16), nullable=False, default="none")

    # Other attributes (0-99)
    fielding: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)
    keeping: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    form: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=50)

    overall_by_role: Mapped[dict[str, int]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    raw_stats: Mapped[dict[str, float | int | str | None] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    is_rookie: Mapped[bool] = mapped_column(nullable=False, default=False)
    primary_overall: Mapped[int] = mapped_column(SmallInteger, nullable=False, index=True)
    sample_balls_bat: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sample_balls_bowl: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    snapshot: Mapped["RatingSnapshot"] = relationship("RatingSnapshot", back_populates="ratings")
    player: Mapped["Player"] = relationship("Player", back_populates="ratings")
