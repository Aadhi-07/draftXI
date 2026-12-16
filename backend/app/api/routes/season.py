import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.database import async_session_maker, get_db
from app.core.security import decode_access_token
from app.models.league import League, LeagueTeam
from app.models.season import Fixture, FixtureStatus, Lineup, MatchBallEvent, Season
from app.models.user import User
from app.services.season_service import (
    compute_standings,
    get_team_squad,
    set_lineup,
    simulate_fixture_and_advance,
    start_season,
)

router = APIRouter(tags=["season"])


class SeasonFeedHub:
    def __init__(self) -> None:
        self._connections: dict[uuid.UUID, set[WebSocket]] = {}

    async def connect(self, league_id: uuid.UUID, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.setdefault(league_id, set()).add(ws)

    def disconnect(self, league_id: uuid.UUID, ws: WebSocket) -> None:
        conns = self._connections.get(league_id)
        if conns and ws in conns:
            conns.remove(ws)

    async def broadcast(self, league_id: uuid.UUID, payload: dict[str, Any]) -> None:
        for ws in list(self._connections.get(league_id, set())):
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(league_id, ws)


season_hub = SeasonFeedHub()


class LineupSubmit(BaseModel):
    player_ids: list[str] = Field(min_length=11, max_length=11)
    bowler_indices: list[int] = Field(min_length=5, max_length=11)


async def _require_member(
    db: AsyncSession, league_id: uuid.UUID, user_id: uuid.UUID
) -> LeagueTeam:
    team = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.league_id == league_id,
            LeagueTeam.user_id == user_id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if team is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this league.",
        )
    return team


async def _serialize_season(db: AsyncSession, league_id: uuid.UUID) -> dict[str, Any]:
    league = await db.scalar(
        select(League).where(League.id == league_id).options(selectinload(League.teams))
    )
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

    season = await db.scalar(
        select(Season)
        .where(Season.league_id == league_id)
        .options(selectinload(Season.fixtures).selectinload(Fixture.lineups))
    )
    if season is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Season not started.")

    active_teams = [t for t in league.teams if not t.is_kicked]
    team_names = {t.id: t.team_name for t in active_teams}
    fixtures = sorted(season.fixtures, key=lambda f: (f.round_number, f.scheduled_at))
    standings = compute_standings(active_teams, fixtures, fmt=league.format)

    return {
        "season": {
            "id": str(season.id),
            "league_id": str(league.id),
            "league_name": league.name,
            "commissioner_id": str(league.commissioner_id),
            "status": season.status.value,
            "champion_team_id": str(season.champion_team_id) if season.champion_team_id else None,
            "champion_team_name": team_names.get(season.champion_team_id)
            if season.champion_team_id
            else None,
        },
        "standings": standings,
        "fixtures": [
            {
                "id": str(f.id),
                "round_number": f.round_number,
                "stage": f.stage.value,
                "home_team_id": str(f.home_team_id),
                "home_team_name": team_names.get(f.home_team_id, ""),
                "away_team_id": str(f.away_team_id),
                "away_team_name": team_names.get(f.away_team_id, ""),
                "pitch_type": f.pitch_type,
                "scheduled_at": f.scheduled_at.isoformat(),
                "status": f.status.value,
                "winner_team_id": str(f.winner_team_id) if f.winner_team_id else None,
                "result_summary": f.result_summary,
                "lineup_team_ids": [str(l.team_id) for l in f.lineups],
            }
            for f in fixtures
        ],
    }


@router.post("/api/leagues/{league_id}/season/start")
async def api_start_season(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await start_season(db, league_id, current_user)
    return await _serialize_season(db, league_id)


@router.get("/api/leagues/{league_id}/season")
async def api_get_season(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_member(db, league_id, current_user.id)
    return await _serialize_season(db, league_id)


@router.get("/api/leagues/{league_id}/squad")
async def api_get_my_squad(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    team = await _require_member(db, league_id, current_user.id)
    squad = await get_team_squad(db, league_id, team.id)
    return [
        {
            "player_id": s["player_id"],
            "name": s["name"],
            "primary_role": s["primary_role"],
            "bowling_type": s["bowling_type"],
            "primary_overall": s["primary_overall"],
        }
        for s in squad
    ]


@router.put("/api/fixtures/{fixture_id}/lineup")
async def api_set_lineup(
    fixture_id: uuid.UUID,
    payload: LineupSubmit,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    lineup = await set_lineup(db, fixture_id, current_user, payload.player_ids, payload.bowler_indices)
    return {
        "id": str(lineup.id),
        "fixture_id": str(lineup.fixture_id),
        "team_id": str(lineup.team_id),
        "player_ids": lineup.player_ids,
        "bowler_indices": lineup.bowler_indices,
    }


@router.post("/api/fixtures/{fixture_id}/simulate")
async def api_simulate_fixture(
    fixture_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    fixture = await db.scalar(
        select(Fixture).where(Fixture.id == fixture_id).options(selectinload(Fixture.season))
    )
    if fixture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")
    league = await db.scalar(select(League).where(League.id == fixture.season.league_id))
    if league is None or league.commissioner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the commissioner can trigger immediate simulation.",
        )

    updated = await simulate_fixture_and_advance(db, fixture_id)
    await season_hub.broadcast(
        league.id,
        {
            "type": "fixture_completed",
            "fixture_id": str(updated.id),
            "result_summary": updated.result_summary,
        },
    )
    return {"fixture_id": str(updated.id), "result_summary": updated.result_summary}


@router.get("/api/fixtures/{fixture_id}/match")
async def api_get_match(
    fixture_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    fixture = await db.scalar(
        select(Fixture).where(Fixture.id == fixture_id).options(selectinload(Fixture.season))
    )
    if fixture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")
    await _require_member(db, fixture.season.league_id, current_user.id)

    events = (
        await db.scalars(
            select(MatchBallEvent)
            .where(MatchBallEvent.fixture_id == fixture_id)
            .order_by(MatchBallEvent.seq.asc())
        )
    ).all()

    return {
        "fixture_id": str(fixture.id),
        "status": fixture.status.value,
        "pitch_type": fixture.pitch_type,
        "seed": fixture.seed,
        "result_summary": fixture.result_summary,
        "scorecard": fixture.scorecard,
        "ball_events": [
            {
                "seq": e.seq,
                "innings": e.innings,
                "over": e.over,
                "ball_in_over": e.ball_in_over,
                "phase": e.phase,
                "batter_name": e.batter_name,
                "bowler_name": e.bowler_name,
                "outcome": e.outcome,
                "runs_batter": e.runs_batter,
                "runs_extras": e.runs_extras,
                "is_wicket": e.is_wicket,
                "wicket_kind": e.wicket_kind,
                "total_score": e.total_score,
                "total_wickets": e.total_wickets,
            }
            for e in events
        ],
    }


@router.websocket("/ws/leagues/{league_id}/season")
async def season_websocket(
    websocket: WebSocket,
    league_id: uuid.UUID,
    token: str = Query(...),
) -> None:
    payload = decode_access_token(token)
    if payload is None or "sub" not in payload:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        user_id = uuid.UUID(payload["sub"])
    except ValueError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    async with async_session_maker() as db:
        member = await db.scalar(
            select(LeagueTeam).where(
                LeagueTeam.league_id == league_id,
                LeagueTeam.user_id == user_id,
                LeagueTeam.is_kicked.is_(False),
            )
        )
        if member is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

    await season_hub.connect(league_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        season_hub.disconnect(league_id, websocket)


async def season_scheduler_loop() -> None:
    """Background job that simulates due SCHEDULED fixtures automatically."""
    while True:
        try:
            await asyncio.sleep(10)
            now = datetime.now(UTC)
            async with async_session_maker() as db:
                due = (
                    await db.scalars(
                        select(Fixture)
                        .where(
                            Fixture.status == FixtureStatus.SCHEDULED,
                            Fixture.scheduled_at <= now,
                        )
                        .options(selectinload(Fixture.season))
                        .limit(5)
                    )
                ).all()
                for fx in due:
                    updated = await simulate_fixture_and_advance(db, fx.id)
                    await season_hub.broadcast(
                        fx.season.league_id,
                        {
                            "type": "fixture_completed",
                            "fixture_id": str(updated.id),
                            "result_summary": updated.result_summary,
                        },
                    )
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(5)
