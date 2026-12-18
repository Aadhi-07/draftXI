import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.draft import manager as manager_mod
from app.draft.auction_roles import base_price_for_purse, bid_increment_for
from app.draft.auction_state_machine import AuctionDraftState
from app.draft.manager import DraftRoomManager
from app.draft.state_machine import DraftCandidate, DraftRuleError
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.user import User
from app.main import app


def test_proportional_pricing_for_presets() -> None:
    for purse, exp_base in [(100, 1), (150, 2), (200, 3), (250, 3)]:
        assert base_price_for_purse(purse) == exp_base
        assert bid_increment_for(exp_base, purse=purse) >= 1


@pytest.mark.asyncio
async def test_purse_edit_in_lobby_and_409_after_start() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with sm() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db

    async with sm() as db:
        comm = User(id=uuid.uuid4(), email="pc@example.com", username="pcomm", password_hash="x")
        db.add(comm)
        league = League(
            id=uuid.uuid4(),
            name="Purse League",
            invite_code="PURSE123",
            commissioner_id=comm.id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=8,
            rules={
                "squad_size": 20,
                "min_squad": 15,
                "max_squad": 20,
                "role_minimums": {"opener": 2, "middle_order": 4, "wk": 2, "all_rounder": 2, "pace": 3, "spin": 2},
                "draft_type": "auction",
                "purse": 150,
                "auction_budget": 150,
            },
        )
        db.add(league)
        await db.flush()
        db.add(LeagueTeam(league_id=league.id, user_id=comm.id, team_name="Comm Team"))
        await db.commit()
        lid = str(league.id)
        tok = create_access_token(str(comm.id))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Preset 200 and custom 325 work in LOBBY
        r1 = await client.patch(
            f"/api/leagues/{lid}/rules",
            headers={"Authorization": f"Bearer {tok}"},
            json={"rules": {"squad_size": 20, "min_squad": 15, "max_squad": 20, "draft_type": "auction", "purse": 200}},
        )
        assert r1.status_code == 200
        assert r1.json()["rules"]["purse"] == 200
        assert r1.json()["rules"]["auction_budget"] == 200

        r_custom = await client.patch(
            f"/api/leagues/{lid}/rules",
            headers={"Authorization": f"Bearer {tok}"},
            json={"rules": {"squad_size": 20, "min_squad": 15, "max_squad": 20, "draft_type": "auction", "purse": 325}},
        )
        assert r_custom.status_code == 200
        assert r_custom.json()["rules"]["purse"] == 325

        # Out of bounds rejected (422)
        r_low = await client.patch(
            f"/api/leagues/{lid}/rules",
            headers={"Authorization": f"Bearer {tok}"},
            json={"rules": {"squad_size": 20, "min_squad": 15, "max_squad": 20, "draft_type": "auction", "purse": 40}},
        )
        assert r_low.status_code == 422

        r_high = await client.patch(
            f"/api/leagues/{lid}/rules",
            headers={"Authorization": f"Bearer {tok}"},
            json={"rules": {"squad_size": 20, "min_squad": 15, "max_squad": 20, "draft_type": "auction", "purse": 1200}},
        )
        assert r_high.status_code == 422

        # Move league to DRAFTING -> editing purse returns 409 Conflict
        async with sm() as db:
            lg = await db.get(League, uuid.UUID(lid))
            assert lg is not None
            lg.status = LeagueStatus.DRAFTING
            await db.commit()

        r_locked = await client.patch(
            f"/api/leagues/{lid}/rules",
            headers={"Authorization": f"Bearer {tok}"},
            json={"rules": {"squad_size": 20, "min_squad": 15, "max_squad": 20, "draft_type": "auction", "purse": 250}},
        )
        assert r_locked.status_code == 409

    app.dependency_overrides.clear()
    await engine.dispose()


def test_squad_cap_20_role_cap_and_spot16_reserve_rule() -> None:
    role_mins = {"opener": 2, "middle_order": 4, "wk": 2, "all_rounder": 2, "pace": 3, "spin": 2}
    role_caps = {r: v + 2 for r, v in role_mins.items()}  # opener cap = 4
    auc = AuctionDraftState(
        team_ids=["t1", "t2"],
        squad_size=20,
        min_squad=15,
        role_minimums=role_mins,
        role_maximums=role_caps,
        budget=200,
        min_bid=3,
    )
    assert auc.team_budgets["t1"] == 200
    assert auc.team_budgets["t2"] == 200

    # Fill t1 to 15 players meeting all role minimums at base price 3 (cost 45, budget left = 155)
    idx = 0
    for role, cnt in role_mins.items():
        for _ in range(cnt):
            cand = DraftCandidate(player_id=f"p_{idx}", name=f"P{idx}", primary_role=role, primary_overall=80)
            auc.server_nominate(cand, base_price=3)
            auc.place_bid("t1", 3)
            auc.close_lot()
            idx += 1

    assert len(auc.team_rosters["t1"]) == 15
    assert auc.team_budgets["t1"] == 155

    # Spot 16+: no reserve needed! t1 can bid its entire remaining 155
    cand16 = DraftCandidate(player_id="p_16", name="Opener Extra 1", primary_role="opener", primary_overall=90)
    auc.server_nominate(cand16, base_price=3)
    assert auc.max_bid_for_team("t1") == 155
    auc.place_bid("t1", 100)
    auc.close_lot()
    assert auc.team_budgets["t1"] == 55

    # Add 4th opener (hits opener cap of 4)
    cand17 = DraftCandidate(player_id="p_17", name="Opener Extra 2", primary_role="opener", primary_overall=88)
    auc.server_nominate(cand17, base_price=3)
    auc.place_bid("t1", 3)
    auc.close_lot()

    # 5th opener lot -> t1 is ineligible (auto-passed) because opener cap = 4
    cand18 = DraftCandidate(player_id="p_18", name="Opener 5th", primary_role="opener", primary_overall=85)
    auc.server_nominate(cand18, base_price=3)
    assert not auc.is_team_eligible_for_lot("t1")
    with pytest.raises(DraftRuleError):
        auc.place_bid("t1", 3)


def test_reserve_blocks_bid_making_15_impossible() -> None:
    role_mins = {"opener": 2, "middle_order": 4, "wk": 2, "all_rounder": 2, "pace": 3, "spin": 2}
    auc = AuctionDraftState(
        team_ids=["t1", "t2"],
        squad_size=20,
        min_squad=15,
        role_minimums=role_mins,
        role_maximums={r: v + 2 for r, v in role_mins.items()},
        budget=100,
        min_bid=2,
    )
    cand = DraftCandidate(player_id="p_op", name="Opener 1", primary_role="opener", primary_overall=90)
    auc.server_nominate(cand, base_price=2)
    # Must reserve 14 * 2 = 28 -> max bid = 72
    assert auc.max_bid_for_team("t1") == 72
    with pytest.raises(DraftRuleError, match="max allowable bid"):
        auc.place_bid("t1", 73)


@pytest.mark.asyncio
async def test_mark_done_validation_and_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(manager_mod, "NEXT_LOT_DELAY_SECONDS", 0.0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(manager_mod, "async_session_maker", sm)
    mgr = DraftRoomManager()

    async with sm() as db:
        users = [
            User(id=uuid.uuid4(), email=f"dn{i}@example.com", username=f"dn_{i}", password_hash="x")
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="Done League",
            invite_code="DONE1234",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={
                "squad_size": 20,
                "min_squad": 15,
                "max_squad": 20,
                "role_minimums": {"opener": 2, "middle_order": 4, "wk": 2, "all_rounder": 2, "pace": 3, "spin": 2},
                "draft_type": "auction",
                "purse": 150,
                "set_break_seconds": 0,
            },
        )
        db.add(league)
        await db.flush()
        db.add_all([LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"DN Team {i}") for i, u in enumerate(users)])
        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-dn", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()
        p = Player(id=uuid.uuid4(), name="Opener 1", primary_role="opener")
        db.add(p)
        await db.flush()
        db.add(PlayerRating(snapshot_id=snap.id, player_id=p.id, format=MatchFormat.T20, overall_by_role={"opener": 90}, primary_overall=90))
        await db.commit()

        await mgr.start_draft(db, league.id, users[0])
        # Refused under 15 players
        with pytest.raises(DraftRuleError, match="at least 15 players"):
            await mgr.mark_done(league.id, users[0].id, done=True)

    for t in mgr._timers.values():
        t.cancel()
    await engine.dispose()
