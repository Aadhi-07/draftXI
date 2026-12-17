"""Simulate 4 concurrent WebSocket clients running a 20-player auction end-to-end."""
import asyncio
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.routes import draft as draft_route_mod
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.draft import manager as manager_mod
from app.draft.manager import draft_manager
from app.main import app
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.user import User


async def setup_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    manager_mod.async_session_maker = session_maker
    draft_route_mod.async_session_maker = session_maker

    async def override_get_db():
        async with session_maker() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    async with session_maker() as db:
        users = [
            User(
                id=uuid.uuid4(),
                email=f"bot{i}@example.com",
                username=f"bot_{i}",
                password_hash="x",
            )
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="20-Player Stress Auction",
            invite_code="STRESS20",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={
                "squad_size": 5,  # 4 teams x 5 players = 20 players
                "role_minimums": {"opener": 1, "pace": 1},
                "pick_timer_seconds": 15,
                "draft_type": "auction",
                "auction_budget": 50,
                "auction_order": "overall",
                "auction_min_increment": 1,
                "set_break_seconds": 0,
            },
        )
        db.add(league)
        await db.flush()
        for i, u in enumerate(users):
            db.add(LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"Bot XI {i}"))

        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-sim", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        roles = ["opener", "pace", "middle_order", "all_rounder", "spin"]
        for i in range(25):
            r = roles[i % len(roles)]
            p = Player(id=uuid.uuid4(), name=f"AuctionStar {i + 1}", primary_role=r)
            db.add(p)
            await db.flush()
            db.add(
                PlayerRating(
                    snapshot_id=snap.id,
                    player_id=p.id,
                    format=MatchFormat.T20,
                    overall_by_role={r: 95 - i},
                    primary_overall=95 - i,
                )
            )
        await db.commit()
        league_id = league.id
        tokens = [create_access_token(str(u.id)) for u in users]
        await draft_manager.start_draft(db, league_id, users[0])
    return engine, session_maker, league_id, tokens


def main() -> None:
    import app.core.redis as redis_mod

    engine, session_maker, league_id, tokens = asyncio.run(setup_db())
    redis_mod._redis_client = None
    manager_mod.NEXT_LOT_DELAY_SECONDS = 0.0

    with TestClient(app) as client:
        sockets = [
            client.websocket_connect(f"/ws/leagues/{league_id}/draft?token={tok}")
            for tok in tokens
        ]
        ws_list = [s.__enter__() for s in sockets]
        try:
            for ws in ws_list:
                init = ws.receive_json()
                assert init["type"] == "draft_state"

            def wait_for_event(ws, target_types: tuple[str, ...]) -> dict:
                while True:
                    msg = ws.receive_json()
                    if msg.get("type") in target_types:
                        return msg

            for lot in range(20):
                if lot < 16:
                    ws_list[lot % 4].send_json({"type": "bid", "amount": 2})
                    wait_for_event(ws_list[0], ("draft_state",))
                    ws_list[(lot + 1) % 4].send_json({"type": "bid", "amount": 3})
                    wait_for_event(ws_list[0], ("draft_state",))
                else:
                    ws_list[(lot + 1) % 4].send_json({"type": "bid", "amount": 3})
                    wait_for_event(ws_list[0], ("draft_state",))
                ws_list[0].send_json({"type": "close_lot"})
                wait_for_event(ws_list[0], ("lot_sold", "lot_unsold"))

            res = client.get(
                f"/api/leagues/{league_id}/draft",
                headers={"Authorization": f"Bearer {tokens[0]}"},
            )
            assert res.status_code == 200
            final_state = res.json()
            assert final_state["session"]["status"] == "COMPLETED"
            assert len(final_state["picks"]) == 20
            print("SUCCESS: 4 clients completed 20-player concurrent auction!")
        finally:
            for s in sockets:
                s.__exit__(None, None, None)

    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


if __name__ == "__main__":
    main()
