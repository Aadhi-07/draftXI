import secrets
import string
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.league import League, LeagueStatus, LeagueTeam
from app.models.user import User
from app.schemas.league import (
    LeagueCreate,
    LeagueDetailOut,
    LeagueJoin,
    LeagueOut,
    LeagueRules,
    LeagueRulesUpdate,
    LeagueTeamOut,
)

INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _generate_invite_code(length: int = 8) -> str:
    return "".join(secrets.choice(INVITE_ALPHABET) for _ in range(length))


async def _unique_invite_code(db: AsyncSession) -> str:
    for _ in range(10):
        code = _generate_invite_code()
        exists = await db.scalar(select(League.id).where(League.invite_code == code))
        if exists is None:
            return code
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Could not generate unique invite code.",
    )


def _to_league_out(league: League, team_count: int) -> LeagueOut:
    return LeagueOut(
        id=league.id,
        name=league.name,
        invite_code=league.invite_code,
        commissioner_id=league.commissioner_id,
        format=league.format,
        status=league.status,
        max_teams=league.max_teams,
        rules=LeagueRules.model_validate(league.rules),
        created_at=league.created_at,
        team_count=team_count,
    )


async def create_league(db: AsyncSession, user: User, payload: LeagueCreate) -> LeagueDetailOut:
    invite_code = await _unique_invite_code(db)
    league = League(
        name=payload.name.strip(),
        invite_code=invite_code,
        commissioner_id=user.id,
        format=payload.format,
        status=LeagueStatus.LOBBY,
        max_teams=payload.max_teams,
        rules=payload.rules.model_dump(),
    )
    db.add(league)
    await db.flush()

    team = LeagueTeam(
        league_id=league.id,
        user_id=user.id,
        team_name=payload.team_name.strip(),
    )
    db.add(team)
    await db.commit()
    return await get_league_detail(db, league.id, user)


async def join_league(db: AsyncSession, user: User, payload: LeagueJoin) -> LeagueDetailOut:
    code = payload.invite_code.strip().upper()
    league = await db.scalar(select(League).where(League.invite_code == code))
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid invite code.")

    if league.status != LeagueStatus.LOBBY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="League is no longer accepting new teams.",
        )

    existing_team = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.league_id == league.id,
            LeagueTeam.user_id == user.id,
        )
    )
    if existing_team is not None:
        if existing_team.is_kicked:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You have been removed from this league.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already in this league.",
        )

    active_count = await db.scalar(
        select(func.count(LeagueTeam.id)).where(
            LeagueTeam.league_id == league.id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if (active_count or 0) >= league.max_teams:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="League is full.",
        )

    team = LeagueTeam(
        league_id=league.id,
        user_id=user.id,
        team_name=payload.team_name.strip(),
    )
    db.add(team)
    await db.commit()
    return await get_league_detail(db, league.id, user)


async def list_user_leagues(db: AsyncSession, user: User) -> list[LeagueOut]:
    stmt = (
        select(League)
        .join(LeagueTeam, LeagueTeam.league_id == League.id)
        .where(LeagueTeam.user_id == user.id, LeagueTeam.is_kicked.is_(False))
        .options(selectinload(League.teams))
        .order_by(League.created_at.desc())
    )
    leagues = (await db.scalars(stmt)).all()
    return [
        _to_league_out(league, sum(1 for t in league.teams if not t.is_kicked))
        for league in leagues
    ]


async def get_league_detail(
    db: AsyncSession, league_id: uuid.UUID, user: User
) -> LeagueDetailOut:
    league = await db.scalar(
        select(League)
        .where(League.id == league_id)
        .options(selectinload(League.teams).selectinload(LeagueTeam.user))
    )
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

    active_teams = [t for t in league.teams if not t.is_kicked]
    if not any(t.user_id == user.id for t in active_teams):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this league.",
        )

    active_teams.sort(key=lambda t: t.joined_at)
    return LeagueDetailOut(
        id=league.id,
        name=league.name,
        invite_code=league.invite_code,
        commissioner_id=league.commissioner_id,
        format=league.format,
        status=league.status,
        max_teams=league.max_teams,
        rules=LeagueRules.model_validate(league.rules),
        created_at=league.created_at,
        team_count=len(active_teams),
        teams=[
            LeagueTeamOut(
                id=t.id,
                user_id=t.user_id,
                username=t.user.username,
                team_name=t.team_name,
                draft_position=t.draft_position,
                joined_at=t.joined_at,
            )
            for t in active_teams
        ],
    )


async def update_league_rules(
    db: AsyncSession,
    league_id: uuid.UUID,
    user: User,
    payload: LeagueRulesUpdate,
) -> LeagueDetailOut:
    league = await db.scalar(
        select(League)
        .where(League.id == league_id)
        .options(selectinload(League.teams))
    )
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

    if league.commissioner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the commissioner can edit league rules.",
        )

    if league.status != LeagueStatus.LOBBY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Rules can only be edited while the league is in the lobby.",
        )

    active_count = sum(1 for t in league.teams if not t.is_kicked)
    if payload.max_teams is not None:
        if payload.max_teams < active_count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"max_teams cannot be less than current team count ({active_count}).",
            )
        league.max_teams = payload.max_teams

    if payload.name is not None:
        league.name = payload.name.strip()
    if payload.format is not None:
        league.format = payload.format
    if payload.rules is not None:
        league.rules = payload.rules.model_dump()

    await db.commit()
    return await get_league_detail(db, league.id, user)


async def kick_team(
    db: AsyncSession,
    league_id: uuid.UUID,
    team_id: uuid.UUID,
    user: User,
) -> LeagueDetailOut:
    league = await db.scalar(select(League).where(League.id == league_id))
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

    if league.commissioner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the commissioner can kick teams.",
        )

    if league.status != LeagueStatus.LOBBY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Teams can only be kicked in the lobby.",
        )

    team = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.id == team_id,
            LeagueTeam.league_id == league_id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found.")

    if team.user_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Commissioner cannot kick themselves.",
        )

    team.is_kicked = True
    await db.commit()
    return await get_league_detail(db, league.id, user)
