import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base
from app.draft import manager as manager_mod
from app.draft.auction_roles import (
    AUCTION_SET_ORDER,
    bid_increment_for,
    build_league_auction_pool,
    classify_player_from_stats,
)
from app.draft.auction_state_machine import AuctionDraftState
from app.draft.manager import DraftRoomManager
from app.draft.state_machine import DraftCandidate, DraftRuleError
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.user import User


def _make_pool_entries(per_set: int = 40) -> list[dict]:
    entries = []
    idx = 0
    for srole in AUCTION_SET_ORDER:
        prole = {
            "OPENER": "opener",
            "MIDDLE_ORDER": "middle_order",
            "WICKETKEEPER": "wk",
            "ALL_ROUNDER": "all_rounder",
            "PACE": "pace",
            "SPIN": "spin",
        }[srole]
        btype = "spin" if srole == "SPIN" else ("pace" if srole == "PACE" else "none")
        for i in range(per_set):
            entries.append(
                {
                    "player_id": f"p_{srole}_{i}",
                    "name": f"{srole}_{i}",
                    "primary_role": prole,
                    "auction_role": srole,
                    "bowling_type": btype,
                    "primary_overall": 99 - (i % 40),
                    "raw_stats": {"matches_18m": 10, "matches_24m": 15, "prominence": 95.0 - i * 0.5},
                }
            )
            idx += 1
    # Add inactive players who must be excluded
    entries.append(
        {
            "player_id": "inactive_opener",
            "name": "Inactive Star",
            "primary_role": "opener",
            "auction_role": "OPENER",
            "bowling_type": "none",
            "primary_overall": 99,
            "raw_stats": {"matches_18m": 0, "matches_24m": 0, "prominence": 99.0},
        }
    )
    return entries


@pytest.mark.parametrize("n_managers", [3, 5, 8])
def test_pool_size_matches_2x_slots_x_n_and_disjoint_active(n_managers: int) -> None:
    entries = _make_pool_entries(per_set=100)
    sets, _ = build_league_auction_pool(entries, num_managers=n_managers, fmt="T20")
    expected_slots = {
        "OPENER": 2,
        "MIDDLE_ORDER": 4,
        "WICKETKEEPER": 2,
        "ALL_ROUNDER": 2,
        "PACE": 3,
        "SPIN": 2,
    }
    by_role = {s["role"]: s["player_ids"] for s in sets}
    assert set(by_role.keys()) == set(AUCTION_SET_ORDER)

    all_ids: list[str] = []
    for role, slots in expected_slots.items():
        assert len(by_role[role]) == (2 * slots + 1) * n_managers
        all_ids.extend(by_role[role])

    # No player appears in two sets
    assert len(all_ids) == len(set(all_ids))
    # Inactive player is excluded
    assert "inactive_opener" not in all_ids


def test_classification_from_current_stats_fixtures() -> None:
    # 1. Opener-turned-middle-order (batted 3-7 in 80% of recent 24m innings)
    assert (
        classify_player_from_stats(
            {
                "recent_innings_24m": 20,
                "recent_open_24m": 4,
                "recent_mid_24m": 16,
                "recent_runs_24m": 620,
                "recent_balls_bowled_24m": 0,
                "career_runs": 3200,
                "career_wickets": 0,
            },
            "T20",
            primary_role="opener",  # career/old role was opener, recent stats are middle order
        )
        == "MIDDLE_ORDER"
    )

    # 2. Keeper who bats 4 -> WICKETKEEPER wins over MIDDLE_ORDER
    assert (
        classify_player_from_stats(
            {
                "is_wicketkeeper": True,
                "recent_innings_24m": 18,
                "recent_open_24m": 0,
                "recent_mid_24m": 18,
                "recent_runs_24m": 540,
                "recent_balls_bowled_24m": 0,
            },
            "T20",
            primary_role="wk",
        )
        == "WICKETKEEPER"
    )

    # 3. All-rounder just under threshold (990 runs < 1000, 49 wkts < 50) & below batting/bowling thresholds -> unclassified
    assert (
        classify_player_from_stats(
            {
                "recent_innings_24m": 10,
                "recent_open_24m": 0,
                "recent_mid_24m": 10,
                "recent_runs_24m": 200,
                "recent_balls_bowled_24m": 180,
                "recent_wickets_24m": 8,
                "career_runs": 990,
                "career_wickets": 49,
            },
            "T20",
            bowling_type="pace",
            primary_role="all_rounder",
        )
        == "unclassified"
    )

    # 4. Pure bowler with a few batting runs stays in PACE/SPIN
    assert (
        classify_player_from_stats(
            {
                "recent_innings_24m": 8,
                "recent_open_24m": 0,
                "recent_mid_24m": 2,
                "recent_runs_24m": 95,
                "recent_balls_bowled_24m": 420,
                "recent_wickets_24m": 24,
                "career_runs": 280,
                "career_wickets": 75,
            },
            "T20",
            bowling_type="spin",
            primary_role="spin",
        )
        == "SPIN"
    )


def test_dynamic_increments_and_budget_reserve_rule() -> None:
    assert bid_increment_for(2) == 1
    assert bid_increment_for(19) == 1
    assert bid_increment_for(20) == 2
    assert bid_increment_for(50) == 2
    assert bid_increment_for(51) == 5

    # Purse 150, squad_size 15, base_price 2 -> max bid on 1st slot = 150 - 14*2 = 122
    auc = AuctionDraftState(
        team_ids=["t1", "t2"],
        squad_size=15,
        role_minimums={"opener": 2},
        budget=150,
        min_bid=2,
    )
    cand = DraftCandidate(player_id="p1", name="Opener 1", primary_role="opener", primary_overall=90)
    auc.server_nominate(cand, base_price=2)

    assert auc.max_bid_for_team("t1") == 122
    with pytest.raises(DraftRuleError, match="max allowable bid"):
        auc.place_bid("t1", 123)
    auc.place_bid("t1", 122)
    assert auc.current_bid == 122


@pytest.mark.asyncio
async def test_websocket_snapshot_never_contains_upcoming_player_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(manager_mod, "async_session_maker", session_maker)
    mgr = DraftRoomManager()

    async with session_maker() as db:
        users = [
            User(id=uuid.uuid4(), email=f"np{i}@example.com", username=f"np_{i}", password_hash="x")
            for i in range(4)
        ]
        db.add_all(users)
        league = League(
            id=uuid.uuid4(),
            name="No Peek Auction",
            invite_code="NOPEEK12",
            commissioner_id=users[0].id,
            format=MatchFormat.T20,
            status=LeagueStatus.LOBBY,
            max_teams=4,
            rules={"squad_size": 15, "draft_type": "auction", "auction_budget": 150},
        )
        db.add(league)
        await db.flush()
        db.add_all([LeagueTeam(league_id=league.id, user_id=u.id, team_name=f"NP Team {i}") for i, u in enumerate(users)])
        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-np", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        upcoming_ids: list[str] = []
        for i in range(5):
            p = Player(id=uuid.uuid4(), name=f"Opener_{i}", primary_role="opener")
            db.add(p)
            await db.flush()
            upcoming_ids.append(str(p.id))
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

        state = await mgr.start_draft(db, league.id, users[0])
        assert "upcoming_players" not in state["auction"]
        nominated_id = state["auction"]["nominated_player"]["player_id"]
        serialized_str = str(state)
        for uid in upcoming_ids:
            if uid != nominated_id:
                assert uid not in serialized_str

    for t in mgr._timers.values():
        t.cancel()
    await engine.dispose()
