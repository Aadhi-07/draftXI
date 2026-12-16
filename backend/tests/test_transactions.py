from app.api.routes.transactions import check_role_minimums


def test_role_minimum_validation_for_trades_and_waivers() -> None:
    mins = {"opener": 2, "wk": 1, "all_rounder": 2, "pace": 3, "spin": 2}
    valid_roster = [
        "opener", "opener", "wk", "all_rounder", "all_rounder",
        "pace", "pace", "pace", "spin", "spin",
        "middle_order", "middle_order", "middle_order", "middle_order", "middle_order",
    ]
    assert check_role_minimums(valid_roster, mins) is None

    # Dropping the only WK violates minimum
    invalid_roster = [r for r in valid_roster if r != "wk"] + ["middle_order"]
    err = check_role_minimums(invalid_roster, mins)
    assert err is not None and "wk" in err
