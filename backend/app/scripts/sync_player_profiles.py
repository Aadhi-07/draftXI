"""Sync curated 2026 player profiles (names, roles, styles, photos, separated stats) into Postgres."""

from __future__ import annotations

import asyncio
import json

from sqlalchemy import select

from app.core.database import async_session_maker
from app.core.player_profiles import load_player_profiles
from app.draft.auction_roles import PRIMARY_ROLE_TO_SET
from app.models.player import Player, PlayerExternalId, PlayerRating


async def sync_profiles() -> int:
    profiles = load_player_profiles()
    if not profiles:
        print("No player_profiles.json found.")
        return 0

    updated = 0
    async with async_session_maker() as db:
        ext_rows = (
            await db.execute(
                select(PlayerExternalId.external_id, PlayerExternalId.player_id).where(
                    PlayerExternalId.source == "cricsheet"
                )
            )
        ).all()
        ext_to_pid = {eid: pid for eid, pid in ext_rows}

        for cs_id, prof in profiles.items():
            pid = ext_to_pid.get(cs_id)
            if pid is None:
                continue
            player = await db.get(Player, pid)
            if player is None:
                continue

            if prof.get("full_name"):
                player.name = prof["full_name"]
            if prof.get("country"):
                player.country = prof["country"]
            if prof.get("batting_hand"):
                player.batting_hand = prof["batting_hand"]
            if prof.get("bowling_style"):
                player.bowling_style = prof["bowling_style"]
            if prof.get("image_url"):
                player.image_url = prof["image_url"]
            if prof.get("player_category"):
                player.player_category = prof["player_category"]
            if prof.get("metadata_source") == "curated_2026":
                player.primary_role = prof["primary_role"]
                player.auction_role = PRIMARY_ROLE_TO_SET.get(prof["primary_role"], prof.get("auction_role"))
                player.bowling_type = prof["bowling_type"]
                player.metadata_source = "curated_2026"

            p_stats = prof.get("stats") or {}
            if p_stats:
                ratings = (
                    await db.scalars(
                        select(PlayerRating).where(PlayerRating.player_id == pid)
                    )
                ).all()
                for r in ratings:
                    rs = dict(r.raw_stats or {})
                    rs["ipl"] = p_stats.get("ipl")
                    rs["t20i"] = p_stats.get("t20i")
                    rs["t20_overall"] = p_stats.get("t20_overall")
                    rs["stats_season_label"] = prof.get("stats_season_label")
                    if prof.get("country"):
                        rs["country"] = prof["country"]
                    r.raw_stats = rs
                    if prof.get("metadata_source") == "curated_2026":
                        r.bowling_type = prof["bowling_type"]
            updated += 1

        await db.commit()
    print(f"Synced {updated} player profiles into Postgres.")
    return updated


if __name__ == "__main__":
    asyncio.run(sync_profiles())
