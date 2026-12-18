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

    # Fill t1 to 12 players across exact role caps at base price 3 (cost 36, budget left = 164)
    picks_to_12 = [
        ("opener", 2),
        ("middle_order", 4),
        ("wk", 2),
        ("all_rounder", 2),
        ("pace", 2),
    ]
    idx = 0
    for role, cnt in picks_to_12:
        for _ in range(cnt):
            cand = DraftCandidate(player_id=f"p_{idx}", name=f"P{idx}", primary_role=role, primary_overall=80)
            auc.server_nominate(cand, base_price=3)
            auc.place_bid("t1", 3)
            auc.close_lot()
            idx += 1

    assert len(auc.team_rosters["t1"]) == 12
    assert auc.team_budgets["t1"] == 164

    # Manager with 12 players is out of the auction (cannot bid)
    cand13 = DraftCandidate(player_id="p_13", name="Extra Spin", primary_role="spin", primary_overall=90)
    auc.server_nominate(cand13, base_price=3)
    assert auc.max_bid_for_team("t1") == 0
    assert not auc.is_team_eligible_for_lot("t1")
    with pytest.raises(DraftRuleError):
        auc.place_bid("t1", 3)


def test_role_cap_autopasses_and_reserve_blocks_impossible_12() -> None:
    role_slots = {"opener": 2, "middle_order": 4, "wk": 2, "all_rounder": 2, "pace": 3, "spin": 2}
    auc = AuctionDraftState(
        team_ids=["t1", "t2"],
        squad_size=12,
        min_squad=11,
        role_minimums=role_slots,
        role_maximums=role_slots,
        budget=100,
        min_bid=2,
    )
    cand = DraftCandidate(player_id="p_op1", name="Opener 1", primary_role="opener", primary_overall=90)
    auc.server_nominate(cand, base_price=2)
    # Must reserve 11 * 2 = 22 -> max bid = 78
    assert auc.max_bid_for_team("t1") == 78
    with pytest.raises(DraftRuleError, match="max allowable bid"):
        auc.place_bid("t1", 79)

    # Buy 2 openers for t1 -> 3rd opener lot must auto-pass t1
    auc.place_bid("t1", 2)
    auc.close_lot()
    cand2 = DraftCandidate(player_id="p_op2", name="Opener 2", primary_role="opener", primary_overall=88)
    auc.server_nominate(cand2, base_price=2)
    auc.place_bid("t1", 2)
    auc.close_lot()

    cand3 = DraftCandidate(player_id="p_op3", name="Opener 3", primary_role="opener", primary_overall=85)
    auc.server_nominate(cand3, base_price=2)
    assert not auc.is_team_eligible_for_lot("t1")
    with pytest.raises(DraftRuleError):
        auc.place_bid("t1", 2)


def test_auction_completes_when_all_managers_hit_12() -> None:
    role_slots = {"opener": 2, "middle_order": 4, "wk": 2, "all_rounder": 2, "pace": 3, "spin": 2}
    auc = AuctionDraftState(
        team_ids=["t1", "t2"],
        squad_size=12,
        min_squad=11,
        role_minimums=role_slots,
        role_maximums=role_slots,
        budget=150,
        min_bid=2,
    )
    roles = ["opener", "opener", "middle_order", "middle_order", "middle_order", "middle_order", "wk", "wk", "all_rounder", "all_rounder", "pace", "pace"]
    for tid in ("t1", "t2"):
        for i, role in enumerate(roles):
            cand = DraftCandidate(player_id=f"{tid}_{i}", name=f"{tid} P{i}", primary_role=role, primary_overall=80)
            auc.server_nominate(cand, base_price=2)
            auc.place_bid(tid, 2)
            auc.close_lot()
    assert auc.status == "COMPLETED"
    assert auc.is_auction_complete() is True
