import pytest

from app.draft.auction_state_machine import AuctionDraftState
from app.draft.state_machine import DraftCandidate, DraftRuleError


def test_auction_budget_guardrail_and_completion() -> None:
    state = AuctionDraftState(
        team_ids=["t0", "t1"],
        squad_size=3,
        role_minimums={"opener": 1, "pace": 1},
        budget=10,
        min_bid=1,
    )
    p1 = DraftCandidate("p1", "Opener 1", "opener", 90)
    p2 = DraftCandidate("p2", "Pace 1", "pace", 88)
    p3 = DraftCandidate("p3", "Mid 1", "middle_order", 85)
    p4 = DraftCandidate("p4", "Opener 2", "opener", 82)
    p5 = DraftCandidate("p5", "Pace 2", "pace", 80)
    p6 = DraftCandidate("p6", "Mid 2", "middle_order", 78)

    # With budget 10 and 3 slots, max bid on slot 1 is 10 - 2*1 = 8
    assert state.max_bid_for_team("t0") == 8
    state.nominate("t0", p1, opening_bid=2)
    with pytest.raises(DraftRuleError, match="max allowable bid"):
        state.place_bid("t1", 9)

    state.place_bid("t1", 8)
    winner, _, price = state.close_lot()
    assert (winner, price) == ("t1", 8)
    assert state.team_budgets["t1"] == 2

    # Finish remaining lots:
    # t1 (needs pace, any): p2 (pace)
    # t0 (needs opener, pace, any): p4 (opener)
    # t1 (needs any): p3 (mid) -> t1 full
    # t0 (needs pace, any): p5 (pace), p6 (mid) -> t0 full
    for cand in (p2, p4, p3, p5, p6):
        nom = state.current_nominator_team_id
        assert nom is not None
        state.nominate(nom, cand)
        state.close_lot()

    assert state.status == "COMPLETED"
    assert len(state.team_rosters["t0"]) == 3
    assert len(state.team_rosters["t1"]) == 3
