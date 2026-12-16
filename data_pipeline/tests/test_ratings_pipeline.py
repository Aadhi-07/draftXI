from pathlib import Path

import pandas as pd

from pipeline.compute_ratings import compute_ratings, compute_t20_ratings


def test_shrinkage_and_percentile_bounds(tmp_path: Path) -> None:
    proc_dir = tmp_path / "processed"
    raw_dir = tmp_path / "raw"
    proc_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    # Create minimal people.csv
    pd.DataFrame(
        [
            {"identifier": "p1", "name": "Star Opener", "key_cricinfo": "101"},
            {"identifier": "p2", "name": "Small Sample", "key_cricinfo": "102"},
            {"identifier": "b1", "name": "Top Pace", "key_cricinfo": "201"},
        ]
    ).to_csv(raw_dir / "people.csv", index=False)

    # Create synthetic balls: p1 bats 200 balls at 2 runs/ball, p2 bats 10 balls at 4 runs/ball
    rows = []
    for i in range(200):
        rows.append(
            {
                "match_id": f"m{i // 20}",
                "competition": "ipl",
                "season_year": 2024,
                "innings": 1,
                "over": i % 6,
                "ball_in_over": (i % 6) + 1,
                "phase": "powerplay",
                "batter_id": "p1",
                "batter_name": "Star Opener",
                "bowler_id": "b1",
                "bowler_name": "Top Pace",
                "runs_batter": 2,
                "runs_extras": 0,
                "runs_total": 2,
                "is_wide": False,
                "is_noball": False,
                "is_legal": True,
                "is_wicket": False,
                "wicket_kind": None,
                "player_out_id": None,
                "fielder_id": None,
            }
        )
    for i in range(10):
        rows.append(
            {
                "match_id": "m_small",
                "competition": "ipl",
                "season_year": 2024,
                "innings": 1,
                "over": 1,
                "ball_in_over": i + 1,
                "phase": "powerplay",
                "batter_id": "p2",
                "batter_name": "Small Sample",
                "bowler_id": "b1",
                "bowler_name": "Top Pace",
                "runs_batter": 4,
                "runs_extras": 0,
                "runs_total": 4,
                "is_wide": False,
                "is_noball": False,
                "is_legal": True,
                "is_wicket": False,
                "wicket_kind": None,
                "player_out_id": None,
                "fielder_id": None,
            }
        )

    pd.DataFrame(rows).to_parquet(proc_dir / "t20_balls.parquet", index=False)
    pd.DataFrame(
        [
            {
                "cricsheet_id": "p1",
                "name": "Star Opener",
                "open_innings": 10,
                "total_bat_innings": 10,
                "stumpings": 0,
                "catches": 2,
                "balls_bowled": 0,
                "pp_balls_bowled": 0,
                "mid_balls_bowled": 0,
            },
            {
                "cricsheet_id": "p2",
                "name": "Small Sample",
                "open_innings": 1,
                "total_bat_innings": 1,
                "stumpings": 0,
                "catches": 0,
                "balls_bowled": 0,
                "pp_balls_bowled": 0,
                "mid_balls_bowled": 0,
            },
            {
                "cricsheet_id": "b1",
                "name": "Top Pace",
                "open_innings": 0,
                "total_bat_innings": 0,
                "stumpings": 0,
                "catches": 1,
                "balls_bowled": 210,
                "pp_balls_bowled": 150,
                "mid_balls_bowled": 60,
            },
        ]
    ).to_parquet(proc_dir / "t20_players_raw.parquet", index=False)

    ratings = compute_ratings(
        fmt="T20",
        data_dir=tmp_path,
        metadata_csv=tmp_path / "nonexistent.csv",
        min_bat_innings=1,
        min_bowl_balls=50,
    )
    by_id = ratings.set_index("cricsheet_id")
    # Small sample player should NOT top the qualified batter
    assert by_id.loc["p1", "bat_tempo"] > by_id.loc["p2", "bat_tempo"]

    # No attribute is null or outside 0-99 for any player in the pool
    attrs = [
        "bat_power", "bat_tempo", "bat_consistency", "bat_anchor",
        "bat_vs_pace", "bat_vs_spin", "bat_clutch",
        "bowl_wicket_taking", "bowl_control", "bowl_powerplay", "bowl_death", "bowl_stamina",
        "fielding", "keeping", "form", "primary_overall",
    ]
    for col in attrs:
        assert not ratings[col].isna().any(), f"Null found in {col}"
        assert (ratings[col] >= 0).all() and (ratings[col] <= 99).all(), f"Out of 0-99 in {col}"
    assert ratings["raw_stats"].notna().all()
