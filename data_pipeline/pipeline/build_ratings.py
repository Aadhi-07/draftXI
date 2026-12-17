import argparse
from pathlib import Path

from pipeline.compute_ratings import compute_ratings
from pipeline.ingest_cricsheet import DEFAULT_DATA_DIR, ingest_format
from pipeline.load_to_db import load_snapshot
from pipeline.sanity_check import print_top_by_role


def build_for_format(
    fmt: str,
    data_dir: Path = DEFAULT_DATA_DIR,
    refresh: bool = False,
    skip_db: bool = False,
    top_n: int = 10,
) -> None:
    fmt = fmt.upper()
    ingest_format(fmt=fmt, data_dir=data_dir, refresh=refresh)
    df = compute_ratings(fmt=fmt, data_dir=data_dir)
    if not skip_db:
        load_snapshot(fmt=fmt, data_dir=data_dir)
    print_top_by_role(df, fmt=fmt, top_n=top_n)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest Cricsheet data, compute ratings, and load snapshots to Postgres."
    )
    parser.add_argument(
        "--format",
        default="all",
        type=str.lower,
        choices=["t20", "odi", "test", "all"],
        help="Format to build (t20, odi, test, or all)",
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--refresh", action="store_true", help="Re-download Cricsheet zips")
    parser.add_argument("--skip-db", action="store_true", help="Skip loading snapshot to DB")
    parser.add_argument("--top", type=int, default=10, help="Print top N players per role")
    args = parser.parse_args()

    formats = ["T20", "ODI", "TEST"] if args.format == "all" else [args.format.upper()]
    for fmt in formats:
        build_for_format(
            fmt=fmt,
            data_dir=args.data_dir,
            refresh=args.refresh,
            skip_db=args.skip_db,
            top_n=args.top,
        )


if __name__ == "__main__":
    main()
