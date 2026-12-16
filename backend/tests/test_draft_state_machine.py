import pytest

from app.draft.state_machine import DraftCandidate, DraftRuleError, SnakeDraftState


def _make_pool() -> list[DraftCandidate]:
    roles = ["opener", "middle_order", "wk", "all_rounder", "pace", "spin"]
    pool = []
    idx = 0
    for r in roles:
        for j in range(15):
            idx += 1
            pool.append(
                DraftCandidate(
                    player_id=f"p{idx}",
                    name=f"{r}_{j}",
                    primary_role=r,
                    primary_overall=95 - j * 2,
                )
            )
    return pool


def test_snake_order_4_teams() -> None:
    state = SnakeDraftState(
        team_ids=["t0", "t1", "t2", "t3"],
        squad_size=3,
        role_minimums={},
    )
    order = [state.team_for_pick(p) for p in range(1, 13)]
    assert order == [
        "t0", "t1", "t2", "t3",  # Round 1
        "t3", "t2", "t1", "t0",  # Round 2
        "t0", "t1", "t2", "t3",  # Round 3
    ]


def test_role_minimum_guard_and_auto_pick_completion() -> None:
    mins = {"opener": 2, "wk": 1, "all_rounder": 2, "pace": 3, "spin": 2}
    state = SnakeDraftState(
        team_ids=["t0", "t1", "t2", "t3"],
        squad_size=15,
        role_minimums=mins,
    )
    pool = _make_pool()

    # Fill 5 middle_order players for t0? Wait: t0 has 15 slots and 10 required minimums.
    # If t0 tries to draft a 6th middle_order player, that would leave 9 slots for 10 minimums -> rejected!
    for i in range(6):
        # Advance t1..t3 using auto_pick until t0 is on the clock
        while state.current_team_id != "t0":
            cand = state.choose_auto_pick(pool)
            state.make_pick(state.current_team_id, cand)
            pool = [c for c in pool if c.player_id != cand.player_id]

        mid_cand = next(c for c in pool if c.primary_role == "middle_order")
        if i < 5:
            state.make_pick("t0", mid_cand)
            pool = [c for c in pool if c.player_id != mid_cand.player_id]
        else:
            with pytest.raises(DraftRuleError, match="role minimums"):
                state.make_pick("t0", mid_cand)

    # Complete the entire draft via auto_pick
    while state.status != "COMPLETED":
        tid = state.current_team_id
        assert tid is not None
        cand = state.choose_auto_pick(pool)
        state.make_pick(tid, cand)
        pool = [c for c in pool if c.player_id != cand.player_id]

    assert state.status == "COMPLETED"
    for tid in state.team_ids:
        assert len(state.team_rosters[tid]) == 15
        assert state.unmet_role_minimums(tid) == {}


def test_pause_resume_and_turn_enforcement() -> None:
    state = SnakeDraftState(team_ids=["t0", "t1"], squad_size=2, role_minimums={})
    c1 = DraftCandidate("p1", "Player 1", "opener", 90)
    c2 = DraftCandidate("p2", "Player 2", "pace", 88)

    with pytest.raises(DraftRuleError, match="not this team's turn"):
        state.make_pick("t1", c1)

    state.pause()
    with pytest.raises(DraftRuleError, match="PAUSED"):
        state.make_pick("t0", c1)

    state.resume()
    pick_num, round_num = state.make_pick("t0", c1)
    assert (pick_num, round_num) == (1, 1)

    # Duplicate player rejected
    with pytest.raises(DraftRuleError, match="already been drafted"):
        state.make_pick("t1", c1)

    state.make_pick("t1", c2)
    assert state.current_team_id == "t1"  # snake round 2 starts with t1
