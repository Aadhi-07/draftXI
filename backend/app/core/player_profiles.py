"""In-memory loader and lookup for the curated 2026 player_profiles.json database.

Provides instant enrichment (accurate full name, country, primary_role, batting_hand,
bowling_style, bowling_type, player_category, image_url, and separated IPL / T20I / T20 stats)
for API responses, WebSocket payloads, and DB sync scripts.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

PROFILES_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "player_profiles.json"

ROLE_DISPLAY_LABELS: dict[str, str] = {
    "opener": "Opening Batter",
    "middle_order": "Middle Order Batter",
    "wk": "Wicketkeeper Batter",
    "all_rounder": "All-Rounder",
    "pace": "Fast Bowler",
    "spin": "Spin Bowler",
}


@lru_cache(maxsize=1)
def load_player_profiles() -> dict[str, dict[str, Any]]:
    if not PROFILES_PATH.exists():
        return {}
    try:
        data = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_profile_by_cricsheet_id(cricsheet_id: str | None) -> dict[str, Any] | None:
    if not cricsheet_id:
        return None
    return load_player_profiles().get(str(cricsheet_id))


def enrich_player_payload(
    *,
    cricsheet_id: str | None,
    name: str,
    country: str | None,
    primary_role: str,
    batting_hand: str | None,
    bowling_style: str | None,
    bowling_type: str,
    image_url: str | None = None,
    player_category: str | None = None,
    raw_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prof = get_profile_by_cricsheet_id(cricsheet_id)
    merged_raw = dict(raw_stats or {})
    if prof:
        p_stats = prof.get("stats") or {}
        if p_stats:
            merged_raw.setdefault("ipl", p_stats.get("ipl"))
            merged_raw.setdefault("t20i", p_stats.get("t20i"))
            merged_raw.setdefault("t20_overall", p_stats.get("t20_overall"))
            merged_raw.setdefault(
                "stats_season_label",
                prof.get("stats_season_label", "IPL 2008-2026 | T20I 2005-2026"),
            )
            # Also ensure top-level country & career fields are accurate
            if prof.get("country"):
                merged_raw["country"] = prof["country"]
            t20_all = p_stats.get("t20_overall") or {}
            if t20_all:
                merged_raw["batting_avg"] = t20_all.get("average", merged_raw.get("batting_avg"))
                merged_raw["strike_rate"] = t20_all.get("strike_rate", merged_raw.get("strike_rate"))
                merged_raw["career_runs"] = t20_all.get("runs", merged_raw.get("career_runs"))
                merged_raw["career_wickets"] = t20_all.get("wickets", merged_raw.get("career_wickets"))
                merged_raw["economy"] = t20_all.get("economy", merged_raw.get("economy"))

        is_curated = prof.get("metadata_source") == "curated_2026"
        return {
            "name": prof.get("full_name") or name,
            "country": prof.get("country") or country,
            "primary_role": (prof.get("primary_role") if is_curated else None) or primary_role,
            "batting_hand": prof.get("batting_hand") or batting_hand,
            "bowling_style": prof.get("bowling_style") or bowling_style,
            "bowling_type": (prof.get("bowling_type") if is_curated else None) or bowling_type,
            "image_url": image_url or prof.get("image_url"),
            "player_category": player_category or prof.get("player_category"),
            "raw_stats": merged_raw,
        }

    return {
        "name": name,
        "country": country,
        "primary_role": primary_role,
        "batting_hand": batting_hand,
        "bowling_style": bowling_style,
        "bowling_type": bowling_type,
        "image_url": image_url,
        "player_category": player_category,
        "raw_stats": merged_raw,
    }
