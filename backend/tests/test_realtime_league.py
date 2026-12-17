import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.routes import draft as draft_route_mod
from app.core.database import Base, get_db
from app.core import redis as redis_mod
from app.core.security import create_access_token
from app.draft import manager as manager_mod
from app.main import app
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.user import User


def _drain_until(ws, target_type: str, limit: int = 20) -> dict:
    for _ in range(limit):
        msg = ws.receive_json()
        if msg.get("type") == target_type:
            return msg
    raise AssertionError(f"Did not receive message of type {target_type}")


def test_four_clients_join_ready_start_late_joiner_and_no_peek(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with sm() as db:
            users = [
                User(
                    id=uuid.uuid4(),
                    email=f"rt{i}@example.com",
                    username=f"rt_user_{i}",
                    password_hash="x",
                )
                for i in range(4)
            ]
            db.add_all(users)
            league = League(
                id=uuid.uuid4(),
                name="Realtime Lobby League",
                invite_code="RTLOBBY1",
                commissioner_id=users[0].id,
                format=MatchFormat.T20,
                status=LeagueStatus.LOBBY,
                max_teams=4,
                rules={"squad_size": 15, "role_minimums": {"opener": 1}, "draft_type": "auction"},
            )
            db.add(league)
            await db.flush()
            # First 3 users are already in the lobby; user 3 joins live!
            for i in range(3):
                db.add(LeagueTeam(league_id=league.id, user_id=users[i].id, team_name=f"RT Team {i}"))

            snap = RatingSnapshot(id=uuid.uuid4(), label="T20-rt", format=MatchFormat.T20)
            db.add(snap)
            await db.flush()

            all_pids: list[str] = []
            for i in range(6):
                p = Player(id=uuid.uuid4(), name=f"RT_Player_{i}", primary_role="opener")
                db.add(p)
                await db.flush()
                all_pids.append(str(p.id))
                db.add(
                    PlayerRating(
                        snapshot_id=snap.id,
                        player_id=p.id,
                        format=MatchFormat.T20,
                        overall_by_role={"opener": 95 - i},
                        primary_overall=95 - i,
                    )
                )
            await db.commit()
            return sm, str(league.id), [create_access_token(str(u.id)) for u in users], [str(u.id) for u in users], all_pids

    session_maker, league_id, tokens, user_ids, all_pids = asyncio.run(_init())
    redis_mod._redis_client = None
    monkeypatch.setattr(manager_mod, "async_session_maker", session_maker)
    monkeypatch.setattr(draft_route_mod, "async_session_maker", session_maker)

    async def override_get_db():
        async with session_maker() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as client:
            with (
                client.websocket_connect(f"/ws/leagues/{league_id}?token={tokens[0]}") as ws0,
                client.websocket_connect(f"/ws/leagues/{league_id}?token={tokens[1]}") as ws1,
                client.websocket_connect(f"/ws/leagues/{league_id}?token={tokens[2]}") as ws2,
            ):
                snap0 = _drain_until(ws0, "league_snapshot")
                snap1 = _drain_until(ws1, "league_snapshot")
                snap2 = _drain_until(ws2, "league_snapshot")
                assert snap0["league"]["team_count"] == 3
                assert snap1["league"]["team_count"] == 3
                assert snap2["league"]["team_count"] == 3

                # 1. User 3 joins via REST -> all 3 connected sockets get MEMBER_JOINED immediately
                join_res = client.post(
                    "/api/leagues/join",
                    headers={"Authorization": f"Bearer {tokens[3]}"},
                    json={"invite_code": "RTLOBBY1", "team_name": "RT Team 3"},
                )
                assert join_res.status_code == 200
                mj0 = _drain_until(ws0, "MEMBER_JOINED")
                mj1 = _drain_until(ws1, "MEMBER_JOINED")
                mj2 = _drain_until(ws2, "MEMBER_JOINED")
                assert mj0["league"]["team_count"] == 4
                assert mj1["league"]["team_count"] == 4
                assert mj2["league"]["team_count"] == 4

                # 2. User 1 readies up -> all receive READY_CHANGED
                ws1.send_json({"type": "toggle_ready"})
                rc0 = _drain_until(ws0, "READY_CHANGED")
                rc2 = _drain_until(ws2, "READY_CHANGED")
                assert user_ids[1] in rc0["ready_user_ids"]
                assert user_ids[1] in rc2["ready_user_ids"]

                # 3. Commissioner starts auction -> all receive AUCTION_STARTING and AUCTION_STARTED
                start_res = client.post(
                    f"/api/leagues/{league_id}/draft/start",
                    headers={"Authorization": f"Bearer {tokens[0]}"},
                )
                assert start_res.status_code == 200
                _drain_until(ws0, "AUCTION_STARTING")
                as1 = _drain_until(ws1, "AUCTION_STARTED")
                as2 = _drain_until(ws2, "AUCTION_STARTED")
                assert as1["draft"]["auction"]["nominated_player"]["name"] == "RT_Player_0"
                assert as2["draft"]["auction"]["nominated_player"]["name"] == "RT_Player_0"

                # 4. Late joiner (user 3) connects AFTER auction started -> lands directly in live room snapshot
                with client.websocket_connect(f"/ws/leagues/{league_id}?token={tokens[3]}") as ws3:
                    late_snap = _drain_until(ws3, "league_snapshot")
                    assert late_snap["league"]["status"] == "DRAFTING"
                    assert late_snap["draft"]["auction"]["nominated_player"]["name"] == "RT_Player_0"

                    # 5. Anti-peek: NO payload contains any un-nominated player IDs
                    nom_id = late_snap["draft"]["auction"]["nominated_player"]["player_id"]
                    rest_draft = client.get(
                        f"/api/leagues/{league_id}/draft",
                        headers={"Authorization": f"Bearer {tokens[3]}"},
                    ).json()
                    for blob in (str(late_snap), str(as1), str(rest_draft)):
                        for pid in all_pids:
                            if pid != nom_id:
                                assert pid not in blob
    finally:
        app.dependency_overrides.clear()
        for t in manager_mod.draft_manager._timers.values():
            t.cancel()
        asyncio.run(engine.dispose())
