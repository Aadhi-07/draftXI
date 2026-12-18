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
from app.draft.manager import draft_manager
from app.models.league import League, LeagueTeam
from app.models.season import Fixture, FixtureStatus, LeagueAuditLog, Lineup, MatchBallEvent, Season
from app.models.user import User
from app.services.season_service import (
    compute_standings,
    get_lineup_context,
    get_team_squad,
    lock_fixture_lineups,
    override_fixture_lineup_lock,
    serialize_lineup,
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
        await draft_manager.broadcast(league_id, payload)
        for ws in list(self._connections.get(league_id, set())):
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(league_id, ws)


season_hub = SeasonFeedHub()


class LineupSubmit(BaseModel):
    player_ids: list[str] = Field(min_length=11, max_length=11)
    bowler_indices: list[int] = Field(min_length=4, max_length=11)


class MatchLineupPut(BaseModel):
    user_id: uuid.UUID | None = None
    playing_xi: list[str]
    captain_id: str | None = None
    vice_captain_id: str | None = None
    bowler_indices: list[int] | None = None
    bowling_plan: dict[str, Any] | None = None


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
                "lineup_lock_at": f.lineup_lock_at.isoformat() if f.lineup_lock_at else None,
                "status": f.status.value,
                "winner_team_id": str(f.winner_team_id) if f.winner_team_id else None,
                "result_summary": f.result_summary,
                "lineup_team_ids": [str(l.team_id) for l in f.lineups],
                "lineup_statuses": {str(l.team_id): l.status for l in f.lineups},
                "is_lineup_locked": bool(
                    f.status != FixtureStatus.SCHEDULED
                    or (f.lineup_lock_at is not None and datetime.now(UTC) >= f.lineup_lock_at.replace(tzinfo=UTC) if f.lineup_lock_at.tzinfo is None else datetime.now(UTC) >= f.lineup_lock_at)
                    or (len(f.lineups) >= 2 and all(l.is_locked for l in f.lineups))
                ) if f.lineup_lock_at is not None else (f.status != FixtureStatus.SCHEDULED or (len(f.lineups) >= 2 and all(l.is_locked for l in f.lineups))),
            }
            for f in fixtures
        ],
    }


class LineupLockOverrideIn(BaseModel):
    extend_minutes: int | None = Field(default=None, ge=1, le=240)
    reopen_team_id: uuid.UUID | None = None


@router.post("/api/leagues/{league_id}/season/start")
async def api_start_season(
    league_id: uuid.UUID,
    force: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await start_season(db, league_id, current_user, force=force)
    return await _serialize_season(db, league_id)


@router.post("/api/leagues/{league_id}/matches/{fixture_id}/lineup-lock-override")
async def api_lineup_lock_override(
    league_id: uuid.UUID,
    fixture_id: uuid.UUID,
    payload: LineupLockOverrideIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    fx = await override_fixture_lineup_lock(
        db,
        league_id,
        fixture_id,
        current_user,
        extend_minutes=payload.extend_minutes,
        reopen_team_id=payload.reopen_team_id,
    )
    await season_hub.broadcast(
        league_id,
        {
            "type": "lineup_lock_extended",
            "fixture_id": str(fx.id),
            "lineup_lock_at": fx.lineup_lock_at.isoformat() if fx.lineup_lock_at else None,
            "reopen_team_id": str(payload.reopen_team_id) if payload.reopen_team_id else None,
        },
    )
    return await _serialize_season(db, league_id)


@router.get("/api/leagues/{league_id}/audit-logs")
async def api_get_audit_logs(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await _require_member(db, league_id, current_user.id)
    logs = (
        await db.scalars(
            select(LeagueAuditLog)
            .where(LeagueAuditLog.league_id == league_id)
            .order_by(LeagueAuditLog.created_at.desc())
            .limit(50)
        )
    ).all()
    return [
        {
            "id": str(lg.id),
            "action": lg.action,
            "actor_user_id": str(lg.actor_user_id) if lg.actor_user_id else None,
            "details": lg.details or {},
            "created_at": lg.created_at.isoformat(),
        }
        for lg in logs
    ]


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
            "bat_power": s["bat_power"],
            "bat_tempo": s["bat_tempo"],
            "bat_consistency": s["bat_consistency"],
            "bowl_wicket_taking": s["bowl_wicket_taking"],
            "bowl_control": s["bowl_control"],
            "fielding": s["fielding"],
            "keeping": s["keeping"],
            "form": s["form"],
        }
        for s in squad
    ]


@router.get("/api/leagues/{league_id}/matches/{match_id}/lineup")
async def api_get_match_lineup(
    league_id: uuid.UUID,
    match_id: uuid.UUID,
    user_id: uuid.UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    return await get_lineup_context(
        db, league_id, match_id, current_user, target_user_id=user_id
    )


@router.put("/api/leagues/{league_id}/matches/{match_id}/lineup")
async def api_put_match_lineup(
    league_id: uuid.UUID,
    match_id: uuid.UUID,
    payload: MatchLineupPut,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    await _require_member(db, league_id, current_user.id)
    if payload.user_id is not None and payload.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own lineup.",
        )
    fixture = await db.scalar(
        select(Fixture).where(Fixture.id == match_id).options(selectinload(Fixture.season))
    )
    if fixture is None or fixture.season.league_id != league_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Match not found.")

    lineup = await set_lineup(
        db,
        match_id,
        current_user,
        payload.playing_xi,
        payload.bowler_indices,
        captain_id=payload.captain_id,
        vice_captain_id=payload.vice_captain_id,
        bowling_plan=payload.bowling_plan,
        require_captains=True,
    )
    return serialize_lineup(lineup)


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

    _, home_l, away_l, newly_locked = await lock_fixture_lineups(db, fixture_id)
    if newly_locked:
        await season_hub.broadcast(
            league.id,
            {
                "type": "lineups_locked",
                "fixture_id": str(fixture_id),
                "home_lineup": serialize_lineup(home_l),
                "away_lineup": serialize_lineup(away_l),
            },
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
    """Background job that locks due lineups and simulates due SCHEDULED fixtures automatically."""
    while True:
        try:
            await asyncio.sleep(10)
            now = datetime.now(UTC)
            async with async_session_maker() as db:
                # 0. Send lineup reminders at 30, 10, 2 minutes before lock
                upcoming = (
                    await db.scalars(
                        select(Fixture)
                        .where(
                            Fixture.status == FixtureStatus.SCHEDULED,
                            Fixture.lineup_lock_at.is_not(None),
                            Fixture.lineup_lock_at > now,
                        )
                        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
                        .limit(20)
                    )
                ).all()
                for fx in upcoming:
                    lock_at = fx.lineup_lock_at
                    if lock_at is None:
                        continue
                    if lock_at.tzinfo is None:
                        lock_at = lock_at.replace(tzinfo=UTC)
                    mins_left = (lock_at - now).total_seconds() / 60.0
                    sent = list(fx.reminders_sent or [])
                    saved_tids = {l.team_id for l in fx.lineups}
                    missing_tids = [
                        str(tid)
                        for tid in (fx.home_team_id, fx.away_team_id)
                        if tid not in saved_tids
                    ]
                    if not missing_tids:
                        continue
                    for thresh in (30, 10, 2):
                        if mins_left <= thresh and thresh not in sent:
                            sent.append(thresh)
                            fx.reminders_sent = sent
                            await db.commit()
                            await season_hub.broadcast(
                                fx.season.league_id,
                                {
                                    "type": "lineup_reminder",
                                    "fixture_id": str(fx.id),
                                    "minutes_remaining": thresh,
                                    "missing_team_ids": missing_tids,
                                    "lineup_lock_at": lock_at.isoformat(),
                                },
                            )

                # 1. Lock saved lineups for fixtures past lineup_lock_at
                to_lock = (
                    await db.scalars(
                        select(Fixture)
                        .where(
                            Fixture.status == FixtureStatus.SCHEDULED,
                            Fixture.lineup_lock_at.is_not(None),
                            Fixture.lineup_lock_at <= now,
                        )
                        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
                        .limit(10)
                    )
                ).all()
                for fx in to_lock:
                    if any(not l.is_locked for l in fx.lineups):
                        _, home_l, away_l, newly_locked = await lock_fixture_lineups(db, fx.id)
                        if newly_locked:
                            await season_hub.broadcast(
                                fx.season.league_id,
                                {
                                    "type": "lineups_locked",
                                    "fixture_id": str(fx.id),
                                    "home_lineup": serialize_lineup(home_l) if home_l else None,
                                    "away_lineup": serialize_lineup(away_l) if away_l else None,
                                },
                            )

                # 2. Simulate fixtures past scheduled_at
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
                    await lock_fixture_lineups(db, fx.id)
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
