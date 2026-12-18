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
    for task in mgr._next_lot_tasks.values():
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


@pytest.mark.asyncio
async def test_highest_bidder_at_deadline_gets_player_once(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(manager_mod, "GOING_CALL_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, team_ids = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    await mgr.place_bid(league_id, user_ids[1], 7)
    async with session_maker() as db:
        sess = await db.scalar(
            manager_mod.select(DraftSession).where(DraftSession.league_id == league_id)
        )
        assert sess is not None
        sess.pick_deadline = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()

    await mgr.auto_pick_if_expired(league_id)

    async with session_maker() as db:
        state = await mgr.serialize_state(db, league_id)
        assert len(state["picks"]) == 1
        assert state["picks"][0]["team_id"] == str(team_ids[1])
        assert state["picks"][0]["price"] == 7
        assert state["auction"]["team_budgets"][str(team_ids[1])] == 13


@pytest.mark.asyncio
async def test_leader_cannot_pass_and_passed_user_blocked_until_next_lot(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, _ = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    await mgr.place_bid(league_id, user_ids[1], 4)
    with pytest.raises(DraftRuleError, match="leader cannot pass"):
        await mgr.pass_lot(league_id, user_ids[1])

    await mgr.pass_lot(league_id, user_ids[2])
    with pytest.raises(DraftRuleError, match="already passed"):
        await mgr.place_bid(league_id, user_ids[2], 5)

    # Close lot -> user_ids[2] can bid on the next lot
    await mgr.close_auction_lot(league_id)
    state = await mgr.place_bid(league_id, user_ids[2], 2)
    assert state["auction"]["current_bid"] == 2


@pytest.mark.asyncio
async def test_all_others_pass_sells_immediately_to_leader(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, team_ids = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    await mgr.place_bid(league_id, user_ids[1], 6)
    await mgr.pass_lot(league_id, user_ids[0])
    await mgr.pass_lot(league_id, user_ids[2])
    state = await mgr.pass_lot(league_id, user_ids[3])

    assert len(state["picks"]) == 1
    assert state["picks"][0]["team_id"] == str(team_ids[1])
    assert state["picks"][0]["price"] == 6
    assert state["auction"]["nominated_player"]["name"] == "Player 3"


@pytest.mark.asyncio
async def test_everyone_passes_no_bids_marks_unsold_immediately(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, _ = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    await mgr.pass_lot(league_id, user_ids[0])
    await mgr.pass_lot(league_id, user_ids[1])
    await mgr.pass_lot(league_id, user_ids[2])
    state = await mgr.pass_lot(league_id, user_ids[3])

    assert len(state["picks"]) == 0
    assert state["auction"]["nominated_player"]["name"] == "Player 3"


@pytest.mark.asyncio
async def test_concurrent_timer_expiry_and_pass_records_only_one_sale(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(manager_mod, "GOING_CALL_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, team_ids = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    await mgr.place_bid(league_id, user_ids[1], 5)
    await mgr.pass_lot(league_id, user_ids[0])
    await mgr.pass_lot(league_id, user_ids[2])

    async with session_maker() as db:
        sess = await db.scalar(
            manager_mod.select(DraftSession).where(DraftSession.league_id == league_id)
        )
        assert sess is not None
        sess.pick_deadline = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()

    await asyncio.gather(
        mgr.auto_pick_if_expired(league_id),
        mgr.pass_lot(league_id, user_ids[3]),
        return_exceptions=True,
    )

    async with session_maker() as db:
        state = await mgr.serialize_state(db, league_id)
        assert len(state["picks"]) == 1
        assert state["picks"][0]["team_id"] == str(team_ids[1])
        assert state["picks"][0]["price"] == 5


@pytest.mark.asyncio
async def test_insufficient_budget_user_is_auto_passed_and_does_not_block_early_close(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, team_ids = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    # Lot 0: user_ids[3] buys Player 0 for 15 (leaving 5 budget for 2 slots -> max_bid=3 on Lot 1 with base_price=2)
    await mgr.place_bid(league_id, user_ids[3], 15)
    await mgr.pass_lot(league_id, user_ids[0])
    await mgr.pass_lot(league_id, user_ids[1])
    await mgr.pass_lot(league_id, user_ids[2])

    # Lot 1: user_ids[1] bids 5 -> next min bid is 6. user_ids[3] only has max_bid 3, so is ineligible!
    state = await mgr.place_bid(league_id, user_ids[1], 5)
    assert str(team_ids[3]) in state["auction"]["ineligible_team_ids"]

    # Only user_ids[0] and user_ids[2] need to pass; user_ids[3] does not block early close!
    await mgr.pass_lot(league_id, user_ids[0])
    final_state = await mgr.pass_lot(league_id, user_ids[2])
    assert len(final_state["picks"]) == 2
    assert final_state["picks"][1]["team_id"] == str(team_ids[1])
    assert final_state["picks"][1]["price"] == 5


@pytest.mark.asyncio
async def test_role_order_strict_sets_and_rating_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(manager_mod, "async_session_maker", session_maker)
    mgr = DraftRoomManager()

    async with session_maker() as db:
        users = [
            User(id=uuid.uuid4(), email=f"ro{i}@example.com", username=f"ro_{i}", password_hash="x")
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="Role Order Auction",
            invite_code="ROLE1234",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={
                "squad_size": 3,
                "role_minimums": {},
                "pick_timer_seconds": 15,
                "draft_type": "auction",
                "auction_budget": 100,
                "set_order": "rating_desc",
                "set_break_seconds": 0,
                "unsold_mode": "end_of_auction",
            },
        )
        db.add(league)
        await db.flush()
        db.add_all([LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"RO Team {i}") for i, u in enumerate(users)])
        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-ro", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        # Add players in scrambled order across all 6 sets, with 2 openers to check rating_desc
        raw_players = [
            ("Spinner A", "spin", 80),
            ("Pacer A", "pace", 82),
            ("Opener Low", "opener", 70),
            ("AR A", "all_rounder", 85),
            ("Keeper A", "wk", 78),
            ("Middle A", "middle_order", 88),
            ("Opener High", "opener", 95),
        ]
        for pname, prole, ovr in raw_players:
            p = Player(id=uuid.uuid4(), name=pname, primary_role=prole)
            db.add(p)
            await db.flush()
            db.add(
                PlayerRating(
                    snapshot_id=snap.id,
                    player_id=p.id,
                    format=MatchFormat.T20,
                    overall_by_role={prole: ovr},
                    primary_overall=ovr,
                )
            )
        await db.commit()

        state = await mgr.start_draft(db, league.id, users[0])
        nominated_names = [state["auction"]["nominated_player"]["name"]]

        # Pass through all 7 players so each goes unsold and we observe strict set nomination order
        for _ in range(6):
            for u in users[:-1]:
                await mgr.pass_lot(league.id, u.id)
            state = await mgr.pass_lot(league.id, users[-1].id)
            if state["auction"]["nominated_player"]:
                nominated_names.append(state["auction"]["nominated_player"]["name"])

        assert nominated_names == [
            "Opener High",
            "Opener Low",
            "Middle A",
            "Keeper A",
            "AR A",
            "Pacer A",
            "Spinner A",
        ]

    for t in mgr._timers.values():
        t.cancel()
    await engine.dispose()


@pytest.mark.asyncio
async def test_server_restart_mid_set_resumes_at_right_player(
    auction_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    mgr, session_maker, league_id, user_ids, _ = auction_env
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        await mgr.start_draft(db, league_id, comm)

    # Move to 2nd player in queue
    await mgr.place_bid(league_id, user_ids[1], 3)
    await mgr.close_auction_lot(league_id)

    async with session_maker() as db:
        before_restart = await mgr.serialize_state(db, league_id)
        expected_player = before_restart["auction"]["nominated_player"]["name"]
        expected_set = before_restart["auction"]["current_set"]

    # Simulate restart with fresh DraftRoomManager
    mgr2 = DraftRoomManager()
    await mgr2.recover_active_timers()
    async with session_maker() as db:
        after_restart = await mgr2.serialize_state(db, league_id)
        assert after_restart["auction"]["nominated_player"]["name"] == expected_player
        assert after_restart["auction"]["current_set"] == expected_set

    for t in mgr2._timers.values():
        t.cancel()


@pytest.mark.asyncio
async def test_unsold_players_do_not_reappear_and_fcfs_claim_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(manager_mod, "async_session_maker", session_maker)
    mgr = DraftRoomManager()

    async with session_maker() as db:
        users = [
            User(id=uuid.uuid4(), email=f"un{i}@example.com", username=f"un_{i}", password_hash="x")
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="No Reauction Test",
            invite_code="UNSD1234",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={
                "squad_size": 2,
                "min_squad": 1,
                "role_minimums": {},
                "pick_timer_seconds": 15,
                "draft_type": "auction",
                "auction_budget": 100,
                "set_order": "rating_desc",
                "set_break_seconds": 0,
            },
        )
        db.add(league)
        await db.flush()
        db.add_all([LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"UN Team {i}") for i, u in enumerate(users)])
        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-un", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        pids = []
        for pname, prole, ovr in [("Opener Unsold", "opener", 90), ("Pacer Next", "pace", 85)]:
            p = Player(id=uuid.uuid4(), name=pname, primary_role=prole)
            db.add(p)
            await db.flush()
            db.add(PlayerRating(snapshot_id=snap.id, player_id=p.id, format=MatchFormat.T20, overall_by_role={prole: ovr}, primary_overall=ovr))
            pids.append(p.id)
        await db.commit()

        state = await mgr.start_draft(db, league.id, users[0])
        assert state["auction"]["nominated_player"]["name"] == "Opener Unsold"

        # Pass Opener Unsold -> moves to Pacer Next
        for u in users[:-1]:
            await mgr.pass_lot(league.id, u.id)
        state = await mgr.pass_lot(league.id, users[-1].id)
        assert state["auction"]["nominated_player"]["name"] == "Pacer Next"

        # Pass Pacer Next -> auction completes immediately (no re-auction, no auto-fill)
        for u in users[:-1]:
            await mgr.pass_lot(league.id, u.id)
        state = await mgr.pass_lot(league.id, users[-1].id)
        assert state["auction"]["phase"] == "COMPLETED"
        assert len(state["picks"]) == 0
        assert len(state["auction"]["unsold_players"]) == 2

        # Two simultaneous FCFS claims of Opener Unsold -> exactly one wins, one fails
        r1, r2 = await asyncio.gather(
            mgr.claim_unsold_player(league.id, users[0].id, pids[0]),
            mgr.claim_unsold_player(league.id, users[1].id, pids[0]),
            return_exceptions=True,
        )
        wins = [r for r in (r1, r2) if not isinstance(r, Exception)]
        errs = [r for r in (r1, r2) if isinstance(r, Exception)]
        assert len(wins) == 1
        assert len(errs) == 1

        # Winner now meets min_squad (1) -> claiming another unsold player is refused
        winner_uid = users[0].id if not isinstance(r1, Exception) else users[1].id
        with pytest.raises(DraftRuleError):
            await mgr.claim_unsold_player(league.id, winner_uid, pids[1])

    for t in mgr._timers.values():
        t.cancel()
    await engine.dispose()


@pytest.mark.asyncio
async def test_manager_with_full_opener_slots_auto_passed_on_opener_lot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(manager_mod, "async_session_maker", session_maker)
    mgr = DraftRoomManager()

    async with session_maker() as db:
        users = [
            User(id=uuid.uuid4(), email=f"cap{i}@example.com", username=f"cap_{i}", password_hash="x")
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="Cap Auction",
            invite_code="CAP12345",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={
                "squad_size": 3,
                "role_minimums": {"opener": 1},
                "role_maximums": {"opener": 1},
                "pick_timer_seconds": 15,
                "draft_type": "auction",
                "auction_budget": 100,
                "set_order": "rating_desc",
                "set_break_seconds": 0,
            },
        )
        db.add(league)
        await db.flush()
        teams = [LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"Cap Team {i}") for i, u in enumerate(users)]
        db.add_all(teams)
        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-cap", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        for pname, prole, ovr in [("Opener 1", "opener", 95), ("Opener 2", "opener", 90), ("Pacer 1", "pace", 85)]:
            p = Player(id=uuid.uuid4(), name=pname, primary_role=prole)
            db.add(p)
            await db.flush()
            db.add(PlayerRating(snapshot_id=snap.id, player_id=p.id, format=MatchFormat.T20, overall_by_role={prole: ovr}, primary_overall=ovr))
        await db.commit()

        await mgr.start_draft(db, league.id, users[0])
        # Team 1 wins Opener 1 (fills its opener cap of 1)
        await mgr.place_bid(league.id, users[1].id, 5)
        await mgr.pass_lot(league.id, users[0].id)
        await mgr.pass_lot(league.id, users[2].id)
        state = await mgr.pass_lot(league.id, users[3].id)

        # Now Opener 2 is on the block -> Team 1 has full opener slots and must be auto-passed
        assert state["auction"]["nominated_player"]["name"] == "Opener 2"
        assert str(teams[1].id) in state["auction"]["ineligible_team_ids"]

    for t in mgr._timers.values():
        t.cancel()
    await engine.dispose()


@pytest.mark.asyncio
async def test_lot_deadline_30s_and_bid_reset_10s(
    auction_env,
) -> None:
    mgr, session_maker, league_id, user_ids, _ = auction_env
    before = datetime.now(UTC)
    async with session_maker() as db:
        comm = await db.get(User, user_ids[0])
        assert comm is not None
        state = await mgr.start_draft(db, league_id, comm)
    after = datetime.now(UTC)

    # New lot deadline must be ~now + 30s (BID_TIMER_SECONDS)
    assert manager_mod.BID_TIMER_SECONDS == 30
    assert manager_mod.BID_RESET_MIN_SECONDS == 10
    assert state["auction"]["bid_timer_seconds"] == 30
    dl = datetime.fromisoformat(state["session"]["pick_deadline"])
    assert 28 <= (dl - before).total_seconds() <= 32
    assert 28 <= (dl - after).total_seconds() <= 32

    # Set deadline to 5s remaining and place a valid bid -> resets to ~now + 10s
    async with session_maker() as db:
        sess = await db.scalar(
            manager_mod.select(DraftSession).where(DraftSession.league_id == league_id)
        )
        assert sess is not None
        sess.pick_deadline = datetime.now(UTC) + timedelta(seconds=5)
        await db.commit()

    bid_before = datetime.now(UTC)
    after_bid_state = await mgr.place_bid(league_id, user_ids[1], 3)
    new_dl = datetime.fromisoformat(after_bid_state["session"]["pick_deadline"])
    assert 8.5 <= (new_dl - bid_before).total_seconds() <= 11.5
