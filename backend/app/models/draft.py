import enum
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
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class DraftStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"


class DraftSession(Base):
    __tablename__ = "draft_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    league_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("leagues.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rating_snapshots.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[DraftStatus] = mapped_column(
        Enum(DraftStatus, name="draft_status"), nullable=False, default=DraftStatus.ACTIVE
    )
    current_pick_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    total_picks: Mapped[int] = mapped_column(Integer, nullable=False)
    pick_timer_seconds: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=60)
    pick_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_remaining_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    nominator_idx: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    nominated_player_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    current_bid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    highest_bidder_team_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    unsold_player_ids: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False, default=list
    )
    passed_user_ids: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False, default=list
    )
    done_user_ids: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False, default=list
    )
    auction_queue: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    picks: Mapped[list["DraftPick"]] = relationship(
        "DraftPick", back_populates="session", cascade="all, delete-orphan"
    )
    chat_messages: Mapped[list["DraftChatMessage"]] = relationship(
        "DraftChatMessage", back_populates="session", cascade="all, delete-orphan"
    )


class DraftPick(Base):
    __tablename__ = "draft_picks"
    __table_args__ = (
        UniqueConstraint("session_id", "pick_number", name="uq_draft_picks_session_pick_num"),
        UniqueConstraint("session_id", "player_id", name="uq_draft_picks_session_player"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("draft_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pick_number: Mapped[int] = mapped_column(Integer, nullable=False)
    round_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    team_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("league_teams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    player_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("players.id", ondelete="RESTRICT"), nullable=False
    )
    price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_auto_pick: Mapped[bool] = mapped_column(nullable=False, default=False)
    picked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["DraftSession"] = relationship("DraftSession", back_populates="picks")


class DraftChatMessage(Base):
    __tablename__ = "draft_chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("draft_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(String(50), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["DraftSession"] = relationship(
        "DraftSession", back_populates="chat_messages"
    )
