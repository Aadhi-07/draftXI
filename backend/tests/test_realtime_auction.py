import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base
from app.draft import manager as manager_mod
from app.draft.manager import DraftRoomManager
from app.draft.state_machine import DraftRuleError
from app.models.draft import DraftSession, DraftStatus
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.user import User


@pytest.fixture
async def auction_env(monkeypatch: pytest.MonkeyPatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(manager_mod, "async_session_maker", session_maker)
    mgr = DraftRoomManager()

    async with session_maker() as db:
        users = [
            User(
                id=uuid.uuid4(),
                email=f"u{i}@example.com",
                username=f"user_{i}",
                password_hash="x",
            )
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="Realtime Auction",
            invite_code="AUC12345",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={
                "squad_size": 3,
                "role_minimums": {"opener": 1, "pace": 1},
                "pick_timer_seconds": 15,
                "draft_type": "auction",
                "auction_budget": 20,
                "auction_order": "overall",
                "auction_min_increment": 1,
            },
        )
        db.add(league)
        await db.flush()

        teams = [
            LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"Team {i}")
            for i, u in enumerate(users)
        ]
        db.add_all(teams)

        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-test", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        roles = ["opener", "pace", "middle_order", "opener", "pace", "middle_order"]
        for idx, role in enumerate(roles):
            p = Player(id=uuid.uuid4(), name=f"Player {idx}", primary_role=role)
            db.add(p)
            await db.flush()
            db.add(
                PlayerRating(
                    snapshot_id=snap.id,
                    player_id=p.id,
                    format=MatchFormat.T20,
                    overall_by_role={role: 90 - idx},
                    primary_overall=90 - idx,
                )
            )
        await db.commit()

        yield mgr, session_maker, league.id, [u.id for u in users], [t.id for t in teams]

    for task in mgr._timers.values():
        task.cancel()
    await engine.dispose()


@pytest.mark.asyncio
async def test_simultaneous_bids_only_one_wins(auction_env) -> None:
    mgr, session_maker, league_id, user_ids, _ = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    # Two users bid the exact same amount (5) concurrently
    results = await asyncio.gather(
        mgr.place_bid(league_id, user_ids[1], 5),
        mgr.place_bid(league_id, user_ids[2], 5),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, DraftRuleError)]
    assert len(successes) == 1
    assert len(failures) == 1


@pytest.mark.asyncio
async def test_bid_after_deadline_and_budget_validation(auction_env) -> None:
    mgr, session_maker, league_id, user_ids, _ = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    # Budget is 20, squad_size is 3, min_bid is 1 -> max bid on 1st slot is 18
    with pytest.raises(DraftRuleError, match="max allowable bid"):
        await mgr.place_bid(league_id, user_ids[1], 19)

    # Expire the deadline in DB and verify bid is rejected
    async with session_maker() as db:
        sess = await db.scalar(
            manager_mod.select(DraftSession).where(DraftSession.league_id == league_id)
        )
        assert sess is not None
        sess.pick_deadline = datetime.now(UTC) - timedelta(seconds=2)
        await db.commit()

    with pytest.raises(DraftRuleError, match="deadline has passed"):
        await mgr.place_bid(league_id, user_ids[1], 2)


@pytest.mark.asyncio
async def test_reconnect_snapshot_and_timer_recovery(auction_env) -> None:
    mgr, session_maker, league_id, user_ids, _ = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    await mgr.place_bid(league_id, user_ids[1], 4)

    # Simulate server restart with a fresh DraftRoomManager recovering timers
    mgr2 = DraftRoomManager()
    async with session_maker() as db:
        snap = await mgr2.serialize_state(db, league_id)
        assert snap["auction"]["current_bid"] == 4
        assert snap["auction"]["nominated_player"]["name"] == "Player 0"
        assert snap["session"]["pick_deadline"] is not None

    await mgr2.recover_active_timers()
    assert league_id in mgr2._timers
    for task in mgr2._timers.values():
        task.cancel()
