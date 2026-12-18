import argparse
import sys
from pathlib import Path

import pandas as pd

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.draft.auction_roles import (  # noqa: E402
    AUCTION_SET_ORDER,
    build_league_auction_pool,
    is_entry_fame_eligible,
    load_fame_filter_config,
    load_manual_player_lists,
)
from pipeline.compute_ratings import compute_ratings  # noqa: E402
from pipeline.ingest_cricsheet import DEFAULT_DATA_DIR  # noqa: E402
from pipeline.load_to_db import load_snapshot  # noqa: E402


def rebuild_and_report(
    fmt: str = "T20",
    managers: int = 5,
    load_db: bool = True,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    fmt = fmt.upper()
    df = compute_ratings(fmt=fmt, data_dir=data_dir)
    if load_db:
        try:
            load_snapshot(fmt=fmt, data_dir=data_dir)
        except Exception as exc:
            print(f"[rebuild_pool] DB load skipped/failed ({exc}); continuing with report.")

    entries: list[dict] = []
    missing_meta: list[str] = []
    for _, row in df.iterrows():
        rs = dict(row["raw_stats"]) if isinstance(row["raw_stats"], dict) else {}
        entry = {
            "player_id": str(row["cricsheet_id"]),
            "cricsheet_id": str(row["cricsheet_id"]),
            "name": str(row["display_name"]),
            "country": row.get("country") if pd.notna(row.get("country")) else None,
            "primary_role": str(row["primary_role"]),
            "auction_role": str(row["auction_role"]),
            "bowling_type": str(row["bowling_type"]),
            "primary_overall": int(row["primary_overall"]),
            "raw_stats": rs,
        }
        if rs.get("missing_metadata"):
            missing_meta.append(f"{entry['name']} ({entry['cricsheet_id']})")
        entries.append(entry)

    fcfg = load_fame_filter_config()
    featured_ids, blocked_ids, _ = load_manual_player_lists()
    sets, logs = build_league_auction_pool(
        entries,
        num_managers=managers,
        fmt=fmt,
        fame_cfg=fcfg,
        featured_ids=featured_ids,
        blocked_ids=blocked_ids,
    )

    by_id = {e["player_id"]: e for e in entries}
    print(f"\n================ {fmt} AUCTION POOL REPORT (N={managers}) ================")
    if logs:
        print("Relaxation / Shrinkage Log:")
        for lg in logs:
            print(f"  * {lg}")
    if missing_meta:
        print(f"Excluded for missing metadata ({len(missing_meta)}): {missing_meta[:25]}")

    for s in sets:
        role = s["role"]
        pids = s["player_ids"]
        all_eligible = [
            e
            for e in entries
            if e["auction_role"] == role
            and is_entry_fame_eligible(
                e,
                min_intl_caps=int(fcfg.get("min_intl_caps", 25)),
                min_ipl_matches=int(fcfg.get("min_ipl_matches", 30)),
                min_active_matches=int(fcfg.get("min_active_matches_any_format", 8)),
                req_latest_ipl=bool(fcfg.get("require_latest_ipl_season", True)),
                featured_ids=featured_ids,
                blocked_ids=blocked_ids,
            )
        ]
        print(f"\n--- {role}: eligible(strict)={len(all_eligible)}, final_pool={len(pids)} ---")
        pool_entries = [by_id[pid] for pid in pids if pid in by_id]
        for e in pool_entries:
            rs = e["raw_stats"]
            print(
                f"  {e['name']} | {e['country']} | caps={rs.get('intl_caps', 0)} | "
                f"IPL={rs.get('ipl_matches', 0)} | rec24={rs.get('matches_24m', 0)} | "
                f"fame={rs.get('fame_score', 0)}"
            )
        lowest_15 = sorted(
            pool_entries, key=lambda x: float(x["raw_stats"].get("fame_score", 0))
        )[:15]
        print(f"  [Lowest 15 fame_score in {role}]:")
        for e in lowest_15:
            rs = e["raw_stats"]
            print(
                f"    - {e['name']} ({e['country']}) fame={rs.get('fame_score', 0)} "
                f"caps={rs.get('intl_caps', 0)} IPL={rs.get('ipl_matches', 0)}"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild auction pool and print fame report.")
    parser.add_argument("--format", default="T20", choices=["T20", "ODI", "TEST", "all"])
    parser.add_argument("--managers", type=int, default=5)
    parser.add_argument("--no-load", action="store_true")
    args = parser.parse_args()

    formats = ["T20", "ODI", "TEST"] if args.format == "all" else [args.format]
    for f in formats:
        rebuild_and_report(fmt=f, managers=args.managers, load_db=not args.no_load)
