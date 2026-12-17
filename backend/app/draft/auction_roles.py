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
