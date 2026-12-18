"""Fetch verified, unique Wikipedia/Wikimedia Commons player photographs into player_profiles.json.

Only accepts thumbnails from Wikipedia articles whose summary confirms the subject is a cricketer,
and enforces URL uniqueness so no two players share the same image.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROFILES_JSON = Path(__file__).resolve().parent.parent.parent / "backend" / "data" / "player_profiles.json"
USER_AGENT = "DraftXI/1.0 (https://github.com/Aadhi-07/draftXI; cricket-draft-app)"


def fetch_wiki_thumb(full_name: str) -> str | None:
    candidates = [full_name, f"{full_name} (cricketer)"]
    for title in candidates:
        slug = urllib.parse.quote(title.replace(" ", "_"))
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
            continue

        desc = (data.get("description") or "").lower()
        extract = (data.get("extract") or "").lower()
        if "cricket" not in desc and "cricket" not in extract and "ipl" not in extract:
            continue

        thumb = (data.get("thumbnail") or {}).get("source")
        if thumb and isinstance(thumb, str) and thumb.startswith("https://"):
            return thumb
    return None


def main(max_players: int = 220) -> None:
    profiles = json.loads(PROFILES_JSON.read_text(encoding="utf-8"))

    # Prioritize curated players first, then top players by IPL + T20I matches
    ordered = sorted(
        profiles.values(),
        key=lambda p: (
            1 if p.get("metadata_source") == "curated_2026" else 0,
            p["stats"]["ipl"]["matches"] * 2 + p["stats"]["t20i"]["matches"],
        ),
        reverse=True,
    )

    used_urls: set[str] = {
        p["image_url"]
        for p in profiles.values()
        if p.get("image_url")
    }

    fetched = 0
    checked = 0
    for p in ordered[:max_players]:
        pid = p["cricsheet_id"]
        if p.get("image_url"):
            continue
        checked += 1
        thumb = fetch_wiki_thumb(p["full_name"])
        if thumb and thumb not in used_urls:
            profiles[pid]["image_url"] = thumb
            used_urls.add(thumb)
            fetched += 1
            print(f"[OK] {p['full_name']} -> {thumb}")
        else:
            print(f"[--] {p['full_name']} (no unique wiki photo)")
        time.sleep(0.05)

    PROFILES_JSON.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding="utf-8")
    total_with_img = sum(1 for p in profiles.values() if p.get("image_url"))
    print(f"Done. Checked {checked}, fetched {fetched} new photos. Total players with photos: {total_with_img}")


if __name__ == "__main__":
    main()
