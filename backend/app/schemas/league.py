import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.league import LeagueStatus, MatchFormat


class RoleMinimums(BaseModel):
    opener: int = Field(default=2, ge=0, le=5)
    middle_order: int = Field(default=4, ge=0, le=6)
    wk: int = Field(default=2, ge=1, le=4)
    all_rounder: int = Field(default=2, ge=0, le=6)
    pace: int = Field(default=3, ge=0, le=8)
    spin: int = Field(default=2, ge=0, le=8)


class LeagueRules(BaseModel):
    squad_size: int = Field(default=15, ge=11, le=20)
    role_minimums: RoleMinimums = Field(default_factory=RoleMinimums)
    pick_timer_seconds: int = Field(default=60, ge=15, le=300)
    draft_type: str = Field(default="snake", pattern=r"^(snake|auction)$")
    auction_budget: int = Field(default=200, ge=50, le=1000)
    base_price_by_set: dict[str, int] | None = None
    auction_order: str = Field(default="overall", pattern=r"^(overall|random)$")
    set_order: str = Field(default="rating_desc", pattern=r"^(rating_desc|random|rating_asc)$")
    unsold_mode: str = Field(default="end_of_auction", pattern=r"^(end_of_auction|end_of_set)$")
    unsold_discount_pct: int = Field(default=25, ge=0, le=75)
    set_break_seconds: int = Field(default=10, ge=0, le=60)
    role_maximums: dict[str, int] | None = None
    auction_min_increment: int = Field(default=1, ge=1, le=20)
    recycle_unsold_players: bool = Field(default=True)
    lineup_lock_minutes: int = Field(default=10, ge=0, le=120)


class LeagueCreate(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    team_name: str = Field(min_length=2, max_length=80)
    format: MatchFormat = MatchFormat.T20
    max_teams: int = Field(default=8, ge=4, le=10)
    rules: LeagueRules = Field(default_factory=LeagueRules)


class LeagueJoin(BaseModel):
    invite_code: str = Field(min_length=4, max_length=12)
    team_name: str = Field(min_length=2, max_length=80)


class LeagueRulesUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=100)
    format: MatchFormat | None = None
    max_teams: int | None = Field(default=None, ge=4, le=10)
    rules: LeagueRules | None = None


class LeagueTeamOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    username: str
    team_name: str
    draft_position: int | None
    joined_at: datetime


class LeagueOut(BaseModel):
    id: uuid.UUID
    name: str
    invite_code: str
    commissioner_id: uuid.UUID
    format: MatchFormat
    status: LeagueStatus
    max_teams: int
    rules: LeagueRules
    created_at: datetime
    team_count: int = 0


class LeagueDetailOut(LeagueOut):
    teams: list[LeagueTeamOut]
