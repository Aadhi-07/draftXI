from pathlib import Path
from typing import Any

import yaml

AUCTION_SET_ORDER: tuple[str, ...] = (
    "OPENER",
    "MIDDLE_ORDER",
    "WICKETKEEPER",
    "ALL_ROUNDER",
    "PACE",
    "SPIN",
)

SET_LABELS: dict[str, str] = {
    "OPENER": "Openers",
    "MIDDLE_ORDER": "Middle Order",
    "WICKETKEEPER": "Wicketkeepers",
    "ALL_ROUNDER": "All-Rounders",
    "PACE": "Pace Bowlers",
    "SPIN": "Spin Bowlers",
    "UNSOLD": "Unsold Re-Auction",
}

SET_TO_PRIMARY_ROLE: dict[str, str] = {
    "OPENER": "opener",
    "MIDDLE_ORDER": "middle_order",
    "WICKETKEEPER": "wk",
    "ALL_ROUNDER": "all_rounder",
    "PACE": "pace",
    "SPIN": "spin",
}

PRIMARY_ROLE_TO_SET: dict[str, str] = {v: k for k, v in SET_TO_PRIMARY_ROLE.items()}

DEFAULT_AUCTION_ROLE_CONFIG: dict[str, Any] = {
    "opener_positions": [1, 2],
    "middle_positions": [3, 4, 5, 6, 7],
    "wk_min_keeping": 40,
    "all_rounder_min_bat_overall": 50,
    "all_rounder_min_bowl_overall": 50,
    "all_rounder_min_bat_balls": 120,
    "all_rounder_min_bowl_balls": 180,
}


def load_auction_role_config() -> dict[str, Any]:
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "rating_formulas.yaml"
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if isinstance(data.get("auction_roles"), dict):
            merged = dict(DEFAULT_AUCTION_ROLE_CONFIG)
            merged.update(data["auction_roles"])
            return merged
    return dict(DEFAULT_AUCTION_ROLE_CONFIG)


def load_auction_pool_config() -> dict[str, Any]:
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "rating_formulas.yaml"
    default_cfg: dict[str, Any] = {
        "purse": 150,
        "squad_size": 15,
        "bid_timer_seconds": 30,
        "bid_reset_min_seconds": 10,
        "slots_per_manager": {
            "OPENER": 2,
            "MIDDLE_ORDER": 4,
            "WICKETKEEPER": 2,
            "ALL_ROUNDER": 2,
            "PACE": 3,
            "SPIN": 2,
        },
        "base_price_by_set": {r: 2 for r in AUCTION_SET_ORDER},
        "bid_increments": [
            {"max_bid_exclusive": 20, "step": 1},
            {"max_bid_exclusive": 51, "step": 2},
            {"max_bid_exclusive": 999999, "step": 5},
        ],
        "pool_multiplier": 2,
        "min_pool_buffer": 2,
        "classification_window_months": 24,
        "active_window_months": 18,
        "relaxation_factors": [1.0, 0.7, 0.4, 0.0],
    }
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if isinstance(data.get("auction_pool"), dict):
            default_cfg.update(data["auction_pool"])
    return default_cfg


def load_role_classification_config(fmt: str) -> dict[str, Any]:
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "rating_formulas.yaml"
    defaults: dict[str, Any] = {
        "min_active_matches": 5,
        "opener_min_pct": 0.60,
        "opener_min_innings": 15,
        "opener_min_runs": 400,
        "middle_min_pct": 0.60,
        "middle_min_innings": 15,
        "middle_min_runs": 400,
        "wk_min_innings": 15,
        "ar_career_runs": 1000,
        "ar_career_wickets": 50,
        "bowler_career_wickets": 50,
        "bowler_recent_wickets": 20,
        "bowler_recent_balls": 300,
    }
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        rc = (data.get("role_classification") or {}).get(fmt.upper())
        if isinstance(rc, dict):
            defaults.update(rc)
    return defaults


def bid_increment_for(current_bid: int, pool_cfg: dict[str, Any] | None = None) -> int:
    cfg = pool_cfg or load_auction_pool_config()
    for band in cfg.get("bid_increments", []):
        if current_bid < int(band["max_bid_exclusive"]):
            return int(band["step"])
    return 5


def classify_player_from_stats(
    stats: dict[str, Any],
    fmt: str,
    *,
    bowling_type: str | None = None,
    primary_role: str | None = None,
    override_role: str | None = None,
    relaxation: float = 1.0,
) -> str:
    """Classify a player into exactly one set (or 'unclassified') from current 24m stats."""
    if override_role and override_role in AUCTION_SET_ORDER:
        return override_role

    rc = load_role_classification_config(fmt)
    rec_inn = int(stats.get("recent_innings_24m", 0))
    rec_open = int(stats.get("recent_open_24m", 0))
    rec_mid = int(stats.get("recent_mid_24m", 0))
    rec_runs = int(stats.get("recent_runs_24m", 0))
    rec_balls_bwl = int(stats.get("recent_balls_bowled_24m", 0))
    rec_wkts = int(stats.get("recent_wickets_24m", 0))
    car_runs = int(stats.get("career_runs", stats.get("bat_runs", 0)))
    car_wkts = int(stats.get("career_wickets", stats.get("bowl_wickets", 0)))

    btype = (bowling_type or "").strip().lower()
    is_wk = bool(stats.get("is_wicketkeeper")) or (primary_role or "").lower() == "wk"

    # 1. WICKETKEEPER
    if is_wk and rec_inn >= int(rc["wk_min_innings"] * relaxation):
        return "WICKETKEEPER"

    # 2. ALL_ROUNDER
    if (
        car_runs >= int(rc["ar_career_runs"] * relaxation)
        and car_wkts >= int(rc["ar_career_wickets"] * relaxation)
        and rec_inn >= 1
        and rec_balls_bwl >= 1
    ):
        return "ALL_ROUNDER"

    # 3. Batting role (non-keepers)
    if not is_wk and rec_inn > 0:
        if (
            rec_inn >= int(rc["opener_min_innings"] * relaxation)
            and rec_runs >= int(rc["opener_min_runs"] * relaxation)
            and (rec_open / rec_inn) >= float(rc["opener_min_pct"]) * max(0.5, relaxation)
        ):
            return "OPENER"
        if (
            rec_inn >= int(rc["middle_min_innings"] * relaxation)
            and rec_runs >= int(rc["middle_min_runs"] * relaxation)
            and (rec_mid / rec_inn) >= float(rc["middle_min_pct"]) * max(0.5, relaxation)
        ):
            return "MIDDLE_ORDER"

    # 4. Pure bowler
    meets_bowl = (
        car_wkts >= int(rc["bowler_career_wickets"] * relaxation)
        or rec_wkts >= int(rc["bowler_recent_wickets"] * relaxation)
    ) and rec_balls_bwl >= int(rc["bowler_recent_balls"] * relaxation)
    if meets_bowl:
        if btype == "spin":
            return "SPIN"
        if btype == "pace":
            return "PACE"
        return "unclassified"

    return "unclassified"


def build_league_auction_pool(
    player_entries: list[dict[str, Any]],
    num_managers: int,
    fmt: str,
    *,
    set_order: str = "prominence_desc",
    slots_override: dict[str, int] | None = None,
    pool_cfg: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build disjoint 2*slots*N pools per set, ordered by prominence, with threshold step-down."""
    import random

    cfg = pool_cfg or load_auction_pool_config()
    rc = load_role_classification_config(fmt)
    slots_map = slots_override or cfg["slots_per_manager"]
    multiplier = int(cfg.get("pool_multiplier", 2))
    min_active = int(rc.get("min_active_matches", 5))
    relaxations = list(cfg.get("relaxation_factors", [1.0, 0.7, 0.4, 0.0]))

    used_ids: set[str] = set()
    sets_out: list[dict[str, Any]] = []
    logs: list[str] = []

    for set_role in AUCTION_SET_ORDER:
        slots = int(slots_map.get(set_role, 0))
        if slots <= 0:
            continue
        target_size = multiplier * slots * num_managers
        chosen: list[dict[str, Any]] = []

        for factor in relaxations:
            active_min = int(min_active * factor) if factor > 0 else 1
            candidates: list[dict[str, Any]] = []
            for entry in player_entries:
                pid = str(entry["player_id"])
                if pid in used_ids:
                    continue
                stats = entry.get("raw_stats") or {}
                has_activity_stats = "matches_18m" in stats
                if has_activity_stats and int(stats.get("matches_18m", 0)) < active_min:
                    continue

                if factor == 1.0 and entry.get("auction_role") == set_role:
                    candidates.append(entry)
                elif factor < 1.0:
                    # Re-classify with relaxed thresholds or fallback to primary_role
                    derived = (
                        classify_player_from_stats(
                            stats,
                            fmt,
                            bowling_type=entry.get("bowling_type"),
                            primary_role=entry.get("primary_role"),
                            relaxation=factor,
                        )
                        if stats.get("recent_innings_24m") or stats.get("recent_balls_bowled_24m")
                        else entry.get("auction_role")
                    )
                    if derived == set_role or (
                        factor == 0.0
                        and PRIMARY_ROLE_TO_SET.get(str(entry.get("primary_role", "")).lower())
                        == set_role
                    ):
                        candidates.append(entry)

            if set_order == "random":
                random.shuffle(candidates)
            elif set_order == "rating_asc":
                candidates.sort(key=lambda e: (int(e.get("primary_overall", 0)), e.get("name", "")))
            else:
                candidates.sort(
                    key=lambda e: (
                        -float((e.get("raw_stats") or {}).get("prominence", e.get("primary_overall", 0))),
                        -int(e.get("primary_overall", 0)),
                        e.get("name", ""),
                    )
                )
            chosen = candidates[:target_size]
            if factor < 1.0 and chosen:
                logs.append(f"{set_role}: relaxed thresholds (factor={factor}) -> {len(chosen)}/{target_size}")
            if len(chosen) >= target_size:
                break

        for c in chosen:
            used_ids.add(str(c["player_id"]))
        if chosen:
            sets_out.append({"role": set_role, "player_ids": [str(c["player_id"]) for c in chosen]})

    return sets_out, logs


def derive_auction_role(
    primary_role: str | None,
    *,
    bowling_type: str | None = None,
    keeping: int | None = None,
    bat_overall: int | None = None,
    bowl_overall: int | None = None,
    sample_balls_bat: int = 0,
    sample_balls_bowl: int = 0,
    typical_bat_position: int | None = None,
    config: dict[str, Any] | None = None,
) -> str:
    """Map a player to exactly one auction set: OPENER, MIDDLE_ORDER, WICKETKEEPER, ALL_ROUNDER, PACE, or SPIN."""
    cfg = config or load_auction_role_config()
    role_norm = (primary_role or "").strip().lower()
    btype = (bowling_type or "").strip().lower()

    # 1. Designated wicketkeeper
    if role_norm == "wk" or (keeping is not None and keeping >= int(cfg["wk_min_keeping"])):
        return "WICKETKEEPER"

    # 2. All-rounder (explicit role or meaningful batting AND bowling ratings/samples)
    has_ar_ratings = (
        bat_overall is not None
        and bowl_overall is not None
        and bat_overall >= int(cfg["all_rounder_min_bat_overall"])
        and bowl_overall >= int(cfg["all_rounder_min_bowl_overall"])
    )
    has_ar_samples = (
        sample_balls_bat >= int(cfg["all_rounder_min_bat_balls"])
        and sample_balls_bowl >= int(cfg["all_rounder_min_bowl_balls"])
    )
    if role_norm == "all_rounder" or (has_ar_ratings and has_ar_samples):
        return "ALL_ROUNDER"

    # 3. Batters: OPENER (pos 1-2) vs MIDDLE_ORDER (pos 3-7)
    if typical_bat_position is not None:
        if typical_bat_position in cfg["opener_positions"]:
            return "OPENER"
        if typical_bat_position in cfg["middle_positions"]:
            return "MIDDLE_ORDER"
    if role_norm == "opener":
        return "OPENER"
    if role_norm == "middle_order":
        return "MIDDLE_ORDER"

    # 4. Pure bowlers: SPIN vs PACE
    if role_norm == "spin" or btype == "spin":
        return "SPIN"
    if role_norm == "pace" or btype == "pace":
        return "PACE"

    return "MIDDLE_ORDER"
