from app.draft.auction_roles import (
    AUCTION_SET_ORDER,
    build_league_auction_pool,
    is_entry_fame_eligible,
)


def _entry(
    pid: str,
    name: str,
    set_role: str,
    *,
    country: str | None = "India",
    caps: int = 35,
    ipl: int = 40,
    m18_any: int = 12,
    latest_ipl: bool = True,
    ovr: int = 85,
) -> dict:
    prole = {
        "OPENER": "opener",
        "MIDDLE_ORDER": "middle_order",
        "WICKETKEEPER": "wk",
        "ALL_ROUNDER": "all_rounder",
        "PACE": "pace",
        "SPIN": "spin",
    }[set_role]
    return {
        "player_id": pid,
        "cricsheet_id": pid,
        "name": name,
        "country": country,
        "primary_role": prole,
        "auction_role": set_role,
        "bowling_type": "spin" if set_role == "SPIN" else ("pace" if set_role == "PACE" else "none"),
        "primary_overall": ovr,
        "raw_stats": {
            "intl_caps": caps,
            "ipl_matches": ipl,
            "matches_18m_any": m18_any,
            "played_latest_ipl": latest_ipl,
            "country": country,
            "fame_score": round(0.35 * min(100, caps) + 0.25 * min(100, ipl * 0.67) + 0.2 * 50 + 0.2 * ovr, 2),
        },
    }


def test_fame_gate_excludes_domestic_retired_and_blocked_and_includes_active_and_whitelisted() -> None:
    featured = {"wl_1", "blk_1"}
    blocked = {"blk_1"}

    domestic_star = _entry("dom_1", "Domestic Grinder", "OPENER", caps=0, ipl=0, m18_any=15, ovr=92)
    retired_legend = _entry("ret_1", "Retired Legend", "OPENER", caps=200, ipl=150, m18_any=0, latest_ipl=False, ovr=99)
    active_intl = _entry("act_1", "Active Star", "OPENER", caps=35, ipl=10, m18_any=12, latest_ipl=False, ovr=88)
    whitelisted = _entry("wl_1", "Whitelisted Prospect", "OPENER", caps=2, ipl=4, m18_any=2, latest_ipl=False, ovr=70)
    blocked_star = _entry("blk_1", "Blocked Superstar", "OPENER", caps=120, ipl=180, m18_any=20, latest_ipl=True, ovr=98)

    kwargs = dict(
        min_intl_caps=25,
        min_ipl_matches=30,
        min_active_matches=8,
        req_latest_ipl=True,
        featured_ids=featured,
        blocked_ids=blocked,
    )
    assert is_entry_fame_eligible(domestic_star, **kwargs) is False
    assert is_entry_fame_eligible(retired_legend, **kwargs) is False
    assert is_entry_fame_eligible(active_intl, **kwargs) is True
    assert is_entry_fame_eligible(whitelisted, **kwargs) is True
    assert is_entry_fame_eligible(blocked_star, **kwargs) is False


def test_fame_pool_sizes_follow_2x_plus_buffer_and_all_have_name_country_role() -> None:
    entries: list[dict] = []
    for srole in AUCTION_SET_ORDER:
        for i in range(40):
            entries.append(
                _entry(
                    f"{srole}_{i}",
                    f"Full Name {srole} {i}",
                    srole,
                    country="Australia" if i % 2 == 0 else "India",
                    caps=40 + i,
                    ipl=50,
                    m18_any=14,
                    ovr=80,
                )
            )
    # Add domestic-only player who must never enter even if pool is built
    entries.append(_entry("dom_x", "Domestic Only", "OPENER", caps=0, ipl=0, m18_any=20, ovr=99))

    n = 3
    sets, logs = build_league_auction_pool(
        entries,
        num_managers=n,
        fmt="T20",
        featured_ids=set(),
        blocked_ids=set(),
    )
    expected_slots = {
        "OPENER": 2,
        "MIDDLE_ORDER": 4,
        "WICKETKEEPER": 2,
        "ALL_ROUNDER": 2,
        "PACE": 3,
        "SPIN": 2,
    }
    by_role = {s["role"]: s["player_ids"] for s in sets}
    by_id = {e["player_id"]: e for e in entries}

    for role, slots in expected_slots.items():
        assert len(by_role[role]) == (2 * slots + 1) * n
        for pid in by_role[role]:
            p = by_id[pid]
            assert p["name"]
            assert p["country"]
            assert p["auction_role"] == role
            assert pid != "dom_x"
