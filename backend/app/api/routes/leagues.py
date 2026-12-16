import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.league import (
    LeagueCreate,
    LeagueDetailOut,
    LeagueJoin,
    LeagueOut,
    LeagueRulesUpdate,
)
from app.services.league_service import (
    create_league,
    get_league_detail,
    join_league,
    kick_team,
    list_user_leagues,
    update_league_rules,
)

router = APIRouter(prefix="/api/leagues", tags=["leagues"])


@router.post("", response_model=LeagueDetailOut, status_code=status.HTTP_201_CREATED)
async def create(
    payload: LeagueCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LeagueDetailOut:
    return await create_league(db, current_user, payload)


@router.post("/join", response_model=LeagueDetailOut)
async def join(
    payload: LeagueJoin,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LeagueDetailOut:
    return await join_league(db, current_user, payload)


@router.get("", response_model=list[LeagueOut])
async def list_my_leagues(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[LeagueOut]:
    return await list_user_leagues(db, current_user)


@router.get("/{league_id}", response_model=LeagueDetailOut)
async def get_league(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LeagueDetailOut:
    return await get_league_detail(db, league_id, current_user)


@router.patch("/{league_id}/rules", response_model=LeagueDetailOut)
async def patch_rules(
    league_id: uuid.UUID,
    payload: LeagueRulesUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LeagueDetailOut:
    return await update_league_rules(db, league_id, current_user, payload)


@router.post("/{league_id}/kick/{team_id}", response_model=LeagueDetailOut)
async def kick(
    league_id: uuid.UUID,
    team_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LeagueDetailOut:
    return await kick_team(db, league_id, team_id, current_user)
