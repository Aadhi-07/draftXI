import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import async_session_maker, get_db
from app.core.security import decode_access_token
from app.draft.manager import draft_manager
from app.draft.state_machine import DraftRuleError
from app.models.draft import DraftSession
from app.models.league import LeagueTeam
from app.models.user import User

router = APIRouter(tags=["draft"])

HEARTBEAT_INTERVAL_SECONDS = 20


@router.post("/api/leagues/{league_id}/draft/start")
async def start_draft(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    return await draft_manager.start_draft(db, league_id, current_user)


@router.get("/api/leagues/{league_id}/draft")
async def get_draft(
    league_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    member = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.league_id == league_id,
            LeagueTeam.user_id == current_user.id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this league.",
        )
    return await draft_manager.serialize_state(db, league_id)


@router.post("/api/leagues/{league_id}/draft/claim-unsold")
async def claim_unsold_player_route(
    league_id: uuid.UUID,
    payload: dict[str, Any],
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    pid_raw = payload.get("player_id")
    if not pid_raw:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="player_id is required.",
        )
    try:
        return await draft_manager.claim_unsold_player(
            league_id=league_id,
            user_id=current_user.id,
            player_id=uuid.UUID(str(pid_raw)),
        )
    except (DraftRuleError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.websocket("/ws/leagues/{league_id}")
async def league_websocket(
    websocket: WebSocket,
    league_id: uuid.UUID,
    token: str = Query(...),
) -> None:
    await _run_league_socket(websocket, league_id, token, send_league_snapshot=True)


@router.websocket("/ws/leagues/{league_id}/draft")
async def draft_websocket(
    websocket: WebSocket,
    league_id: uuid.UUID,
    token: str = Query(...),
) -> None:
    await _run_league_socket(websocket, league_id, token, send_league_snapshot=False)


async def _run_league_socket(
    websocket: WebSocket,
    league_id: uuid.UUID,
    token: str,
    *,
    send_league_snapshot: bool,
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
        user = await db.scalar(select(User).where(User.id == user_id))
        member = await db.scalar(
            select(LeagueTeam).where(
                LeagueTeam.league_id == league_id,
                LeagueTeam.user_id == user_id,
                LeagueTeam.is_kicked.is_(False),
            )
        )
        if user is None or member is None:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        became_online = await draft_manager.connect(league_id, websocket, user_id=user.id)
        if send_league_snapshot:
            initial_state = await draft_manager.serialize_league_snapshot(db, league_id)
        else:
            try:
                initial_state = await draft_manager.serialize_state(db, league_id)
            except HTTPException:
                initial_state = await draft_manager.serialize_league_snapshot(db, league_id)

    if became_online:
        await draft_manager.broadcast(
            league_id,
            {
                "type": "PRESENCE_ONLINE",
                "user_id": str(user.id),
                "username": user.username,
                "online_user_ids": draft_manager.get_online_user_ids(league_id),
            },
        )

    async def _heartbeat() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
            await websocket.send_json(
                {"type": "ping", "server_time": datetime.now(UTC).isoformat()}
            )

    hb_task = asyncio.create_task(_heartbeat())
    try:
        await websocket.send_json(initial_state)
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")
            try:
                if msg_type in ("set_ready", "ready", "toggle_ready"):
                    if msg_type == "toggle_ready":
                        cur_ready = str(user.id) in draft_manager.get_ready_user_ids(league_id)
                        new_ready = not cur_ready
                    else:
                        new_ready = bool(data.get("ready", True))
                    ready_ids = draft_manager.set_user_ready(league_id, user.id, new_ready)
                    await draft_manager.broadcast(
                        league_id,
                        {
                            "type": "READY_CHANGED",
                            "user_id": str(user.id),
                            "username": user.username,
                            "ready": new_ready,
                            "ready_user_ids": ready_ids,
                        },
                    )
                elif msg_type in ("pick_player", "pick"):
                    pid_raw = data.get("player_id")
                    if not pid_raw:
                        raise DraftRuleError("player_id is required.")
                    await draft_manager.make_pick(
                        league_id=league_id,
                        user_id=user.id,
                        player_id=uuid.UUID(str(pid_raw)),
                    )
                elif msg_type in ("place_bid", "bid"):
                    amt = data.get("amount")
                    if amt is None:
                        raise DraftRuleError("amount is required.")
                    await draft_manager.place_bid(
                        league_id=league_id,
                        user_id=user.id,
                        amount=int(amt),
                    )
                elif msg_type == "pass":
                    await draft_manager.pass_lot(league_id=league_id, user_id=user.id)
                elif msg_type == "claim_unsold":
                    pid_raw = data.get("player_id")
                    if not pid_raw:
                        raise DraftRuleError("player_id is required.")
                    await draft_manager.claim_unsold_player(
                        league_id=league_id,
                        user_id=user.id,
                        player_id=uuid.UUID(str(pid_raw)),
                    )
                elif msg_type in ("mark_done", "toggle_done"):
                    if msg_type == "toggle_done":
                        async with async_session_maker() as db:
                            sess = await db.scalar(
                                select(DraftSession).where(DraftSession.league_id == league_id)
                            )
                            already = sess is not None and str(user.id) in (sess.done_user_ids or [])
                        want_done = not already
                    else:
                        want_done = bool(data.get("done", True))
                    await draft_manager.mark_done(
                        league_id=league_id, user_id=user.id, done=want_done
                    )
                elif msg_type == "skip_player":
                    await draft_manager.skip_player(league_id, user)
                elif msg_type == "skip_set_break":
                    await draft_manager.skip_set_break(league_id, user)
                elif msg_type == "close_lot":
                    await draft_manager.close_auction_lot(league_id=league_id)
                elif msg_type == "pause_draft":
                    await draft_manager.pause_or_resume(league_id, user, pause=True)
                elif msg_type == "resume_draft":
                    await draft_manager.pause_or_resume(league_id, user, pause=False)
                elif msg_type == "chat":
                    await draft_manager.add_chat(league_id, user, str(data.get("message", "")))
                elif msg_type == "ping":
                    await websocket.send_json(
                        {"type": "pong", "server_time": datetime.now(UTC).isoformat()}
                    )
                else:
                    await websocket.send_json(
                        {"type": "error", "detail": f"Unknown message type: {msg_type}"}
                    )
            except (DraftRuleError, ValueError) as exc:
                await websocket.send_json({"type": "error", "detail": str(exc)})
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        hb_task.cancel()
        went_offline_uid = draft_manager.disconnect(league_id, websocket)
        if went_offline_uid is not None:
            await draft_manager.broadcast(
                league_id,
                {
                    "type": "PRESENCE_OFFLINE",
                    "user_id": str(went_offline_uid),
                    "online_user_ids": draft_manager.get_online_user_ids(league_id),
                },
            )
