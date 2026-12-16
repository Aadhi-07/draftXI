import argparse
from pathlib import Path

import pandas as pd

from pipeline.ingest_cricsheet import DEFAULT_DATA_DIR

ROLES = ["opener", "middle_order", "wk", "all_rounder", "pace", "spin"]


def print_top_by_role(df: pd.DataFrame, fmt: str, top_n: int = 10) -> None:
    print(f"\n==================== {fmt} (Total: {len(df)} players) ====================")
    print("Role counts:", df["primary_role"].value_counts().to_dict())
    for role in ROLES:
        sub = df[df["primary_role"] == role].sort_values(
            ["primary_overall", "bat_balls", "bowl_balls"], ascending=[False, False, False]
        )
        print(f"\n--- TOP {top_n} {role.upper()} ({fmt}) ---")
        print(
            f"{'#':>2}  {'Player':<20} {'OVR':>3}  {'PWR':>3} {'TMP':>3} {'CON':>3} "
            f"{'ANC':>3} {'vPC':>3} {'vSP':>3} {'CLT':>3} | {'WKT':>3} {'CTL':>3} {'PP':>3} {'DTH':>3} {'STM':>3} | {'FLD':>3}"
        )
        for idx, (_, r) in enumerate(sub.head(top_n).iterrows(), start=1):
            print(
                f"{idx:>2}. {str(r['display_name'])[:20]:<20} {int(r['primary_overall']):>3}  "
                f"{int(r['bat_power']):>3} {int(r['bat_tempo']):>3} {int(r['bat_consistency']):>3} "
                f"{int(r['bat_anchor']):>3} {int(r['bat_vs_pace']):>3} {int(r['bat_vs_spin']):>3} {int(r['bat_clutch']):>3} | "
                f"{int(r['bowl_wicket_taking']):>3} {int(r['bowl_control']):>3} {int(r['bowl_powerplay']):>3} "
                f"{int(r['bowl_death']):>3} {int(r['bowl_stamina']):>3} | {int(r['fielding']):>3}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Sanity check DraftXI player ratings")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--format", default="ALL", choices=["T20", "ODI", "TEST", "ALL"])
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args()

    formats = ["T20", "ODI", "TEST"] if args.format == "ALL" else [args.format]
    for fmt in formats:
        path = args.data_dir / "processed" / f"{fmt.lower()}_ratings.parquet"
        if path.exists():
            df = pd.read_parquet(path)
            print_top_by_role(df, fmt=fmt, top_n=args.top)


if __name__ == "__main__":
    main()
