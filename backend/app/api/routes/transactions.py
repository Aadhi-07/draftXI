import uuid
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.draft import DraftPick, DraftSession, DraftStatus
from app.models.league import League, LeagueTeam
from app.models.player import Player, PlayerRating
from app.models.transactions import RosterMove, TradeOffer, TradeStatus
from app.models.user import User

router = APIRouter(tags=["transactions"])


class TradePropose(BaseModel):
    receiver_team_id: uuid.UUID
    offered_player_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)
    requested_player_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)


class TradeRespond(BaseModel):
    action: str = Field(pattern=r"^(accept|reject|cancel)$")


class WaiverClaim(BaseModel):
    add_player_id: uuid.UUID
    drop_player_id: uuid.UUID


def check_role_minimums(
    roles_after: list[str], role_minimums: dict[str, int]
) -> str | None:
    counts = Counter(roles_after)
    for role, req in role_minimums.items():
        if counts.get(role, 0) < req:
            return f"Roster would violate minimum for '{role}' ({counts.get(role, 0)}/{req})."
    return None


async def _get_league_and_team(
    db: AsyncSession, league_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[League, LeagueTeam, DraftSession]:
    league = await db.scalar(select(League).where(League.id == league_id))
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")
    team = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.league_id == league_id,
            LeagueTeam.user_id == user_id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if team is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a league member.")
    session = await db.scalar(select(DraftSession).where(DraftSession.league_id == league_id))
    if session is None or session.status != DraftStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Trades and waivers open after the draft completes.",
        )
    return league, team, session


@router.get("/api/leagues/{league_id}/rosters")
async def list_league_rosters(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    _, _, session = await _get_league_and_team(db, league_id, current_user.id)
    teams = (
        await db.scalars(
            select(LeagueTeam).where(LeagueTeam.league_id == league_id, LeagueTeam.is_kicked.is_(False))
        )
    ).all()
    rows = (
        await db.execute(
            select(DraftPick, Player, PlayerRating)
            .join(Player, Player.id == DraftPick.player_id)
            .join(
                PlayerRating,
                (PlayerRating.player_id == Player.id)
                & (PlayerRating.snapshot_id == session.snapshot_id),
            )
            .where(DraftPick.session_id == session.id)
        )
    ).all()
    by_team: dict[uuid.UUID, list[dict[str, Any]]] = {t.id: [] for t in teams}
    for pk, p, r in rows:
        if pk.team_id in by_team:
            by_team[pk.team_id].append(
                {
                    "player_id": str(p.id),
                    "name": p.name,
                    "primary_role": p.primary_role,
                    "primary_overall": r.primary_overall,
                }
            )
    return [
        {"team_id": str(t.id), "team_name": t.team_name, "players": by_team[t.id]}
        for t in teams
    ]


@router.get("/api/leagues/{league_id}/trades")
async def list_trades(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    await _get_league_and_team(db, league_id, current_user.id)
    offers = (
        await db.scalars(
            select(TradeOffer)
            .where(TradeOffer.league_id == league_id)
            .order_by(TradeOffer.created_at.desc())
        )
    ).all()
    teams = {
        str(t.id): t.team_name
        for t in (await db.scalars(select(LeagueTeam).where(LeagueTeam.league_id == league_id))).all()
    }
    return [
        {
            "id": str(o.id),
            "proposer_team_id": str(o.proposer_team_id),
            "proposer_team_name": teams.get(str(o.proposer_team_id), ""),
            "receiver_team_id": str(o.receiver_team_id),
            "receiver_team_name": teams.get(str(o.receiver_team_id), ""),
            "offered_player_ids": o.offered_player_ids,
            "requested_player_ids": o.requested_player_ids,
            "status": o.status.value,
            "created_at": o.created_at.isoformat(),
        }
        for o in offers
    ]


@router.post("/api/leagues/{league_id}/trades", status_code=status.HTTP_201_CREATED)
async def propose_trade(
    league_id: uuid.UUID,
    payload: TradePropose,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    _, proposer, session = await _get_league_and_team(db, league_id, current_user.id)
    if payload.receiver_team_id == proposer.id:
        raise HTTPException(status_code=400, detail="Cannot trade with yourself.")
    if len(payload.offered_player_ids) != len(payload.requested_player_ids):
        raise HTTPException(
            status_code=400, detail="Trades must swap an equal number of players."
        )

    picks = (
        await db.scalars(select(DraftPick).where(DraftPick.session_id == session.id))
    ).all()
    prop_pids = {pk.player_id for pk in picks if pk.team_id == proposer.id}
    recv_pids = {pk.player_id for pk in picks if pk.team_id == payload.receiver_team_id}

    if not set(payload.offered_player_ids).issubset(prop_pids):
        raise HTTPException(status_code=400, detail="Offered players must be on your roster.")
    if not set(payload.requested_player_ids).issubset(recv_pids):
        raise HTTPException(
            status_code=400, detail="Requested players must be on receiver's roster."
        )

    offer = TradeOffer(
        league_id=league_id,
        proposer_team_id=proposer.id,
        receiver_team_id=payload.receiver_team_id,
        offered_player_ids=[str(x) for x in payload.offered_player_ids],
        requested_player_ids=[str(x) for x in payload.requested_player_ids],
        status=TradeStatus.PENDING,
    )
    db.add(offer)
    await db.commit()
    await db.refresh(offer)
    return {"id": str(offer.id), "status": offer.status.value}


@router.post("/api/trades/{trade_id}/respond")
async def respond_trade(
    trade_id: uuid.UUID,
    payload: TradeRespond,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    offer = await db.scalar(select(TradeOffer).where(TradeOffer.id == trade_id))
    if offer is None:
        raise HTTPException(status_code=404, detail="Trade offer not found.")
    if offer.status != TradeStatus.PENDING:
        raise HTTPException(status_code=400, detail="Trade is no longer pending.")

    league, team, session = await _get_league_and_team(db, offer.league_id, current_user.id)

    if payload.action == "cancel":
        if team.id != offer.proposer_team_id:
            raise HTTPException(status_code=403, detail="Only proposer can cancel.")
        offer.status = TradeStatus.CANCELLED
        await db.commit()
        return {"id": str(offer.id), "status": offer.status.value}

    if team.id != offer.receiver_team_id:
        raise HTTPException(status_code=403, detail="Only receiver can accept or reject.")

    if payload.action == "reject":
        offer.status = TradeStatus.REJECTED
        await db.commit()
        return {"id": str(offer.id), "status": offer.status.value}

    # Accept: verify ownership + role minimums, then swap DraftPick.team_id
    picks = (
        await db.scalars(select(DraftPick).where(DraftPick.session_id == session.id))
    ).all()
    pick_by_pid = {str(pk.player_id): pk for pk in picks}

    for pid in offer.offered_player_ids:
        if pid not in pick_by_pid or pick_by_pid[pid].team_id != offer.proposer_team_id:
            raise HTTPException(status_code=400, detail="Offered player no longer on proposer roster.")
    for pid in offer.requested_player_ids:
        if pid not in pick_by_pid or pick_by_pid[pid].team_id != offer.receiver_team_id:
            raise HTTPException(status_code=400, detail="Requested player no longer on receiver roster.")

    # Apply swap in memory & check role minimums
    for pid in offer.offered_player_ids:
        pick_by_pid[pid].team_id = offer.receiver_team_id
    for pid in offer.requested_player_ids:
        pick_by_pid[pid].team_id = offer.proposer_team_id

    all_player_ids = [pk.player_id for pk in picks]
    player_roles = {
        p.id: p.primary_role
        for p in (await db.scalars(select(Player).where(Player.id.in_(all_player_ids)))).all()
    }
    mins = dict((league.rules or {}).get("role_minimums", {}))

    for check_tid in (offer.proposer_team_id, offer.receiver_team_id):
        roles_after = [player_roles[pk.player_id] for pk in picks if pk.team_id == check_tid]
        err = check_role_minimums(roles_after, mins)
        if err:
            raise HTTPException(status_code=400, detail=f"Trade invalid: {err}")

    offer.status = TradeStatus.ACCEPTED
    await db.commit()
    return {"id": str(offer.id), "status": offer.status.value}


@router.get("/api/leagues/{league_id}/free-agents")
async def list_free_agents(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    _, _, session = await _get_league_and_team(db, league_id, current_user.id)
    drafted_ids = {
        pk.player_id
        for pk in (
            await db.scalars(select(DraftPick).where(DraftPick.session_id == session.id))
        ).all()
    }
    rows = (
        await db.execute(
            select(Player, PlayerRating)
            .join(PlayerRating, PlayerRating.player_id == Player.id)
            .where(PlayerRating.snapshot_id == session.snapshot_id)
            .order_by(PlayerRating.primary_overall.desc())
            .limit(200)
        )
    ).all()
    return [
        {
            "player_id": str(p.id),
            "name": p.name,
            "primary_role": p.primary_role,
            "primary_overall": r.primary_overall,
        }
        for p, r in rows
        if p.id not in drafted_ids
    ][:100]


@router.post("/api/leagues/{league_id}/waivers/claim")
async def claim_free_agent(
    league_id: uuid.UUID,
    payload: WaiverClaim,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    league, team, session = await _get_league_and_team(db, league_id, current_user.id)
    picks = (
        await db.scalars(select(DraftPick).where(DraftPick.session_id == session.id))
    ).all()
    drafted_ids = {pk.player_id for pk in picks}

    if payload.add_player_id in drafted_ids:
        raise HTTPException(status_code=400, detail="Player is already on a team.")

    drop_pick = next(
        (pk for pk in picks if pk.team_id == team.id and pk.player_id == payload.drop_player_id),
        None,
    )
    if drop_pick is None:
        raise HTTPException(status_code=400, detail="Drop player is not on your roster.")

    add_player = await db.scalar(select(Player).where(Player.id == payload.add_player_id))
    if add_player is None:
        raise HTTPException(status_code=404, detail="Add player not found.")

    drop_pick.player_id = payload.add_player_id
    team_pids = [pk.player_id for pk in picks if pk.team_id == team.id]
    roles_map = {
        p.id: p.primary_role
        for p in (await db.scalars(select(Player).where(Player.id.in_(team_pids)))).all()
    }
    mins = dict((league.rules or {}).get("role_minimums", {}))
    err = check_role_minimums([roles_map[pid] for pid in team_pids], mins)
    if err:
        raise HTTPException(status_code=400, detail=f"Waiver claim invalid: {err}")

    db.add(
        RosterMove(
            league_id=league_id,
            team_id=team.id,
            add_player_id=payload.add_player_id,
            drop_player_id=payload.drop_player_id,
        )
    )
    await db.commit()
    return {"status": "claimed", "add_player_id": str(payload.add_player_id)}
