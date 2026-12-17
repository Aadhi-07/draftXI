from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from pipeline.ingest_cricsheet import DEFAULT_DATA_DIR

DEFAULT_FORMULAS_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "backend"
    / "app"
    / "config"
    / "rating_formulas.yaml"
)
DEFAULT_METADATA_PATH = Path(__file__).resolve().parent.parent / "metadata.csv"

BOWLER_WICKET_KINDS = {
    "caught",
    "bowled",
    "lbw",
    "stumped",
    "caught and bowled",
    "hit wicket",
}


def load_rating_config(path: Path = DEFAULT_FORMULAS_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _shrink(raw_diff: pd.Series, n: pd.Series, k: float) -> pd.Series:
    """Empirical Bayes shrinkage of a context-adjusted difference toward 0."""
    n_safe = n.fillna(0).astype(float)
    diff_safe = raw_diff.fillna(0.0).astype(float)
    return diff_safe * (n_safe / (n_safe + k))


def _to_role_percentile(
    values: pd.Series,
    roles: pd.Series,
    qualified_mask: pd.Series,
    unqualified_default: int = 35,
) -> pd.Series:
    """Convert values to 0-99 integer percentiles within each (format, role) pool."""
    out = pd.Series(unqualified_default, index=values.index, dtype=int)
    for role_name, idx in roles.groupby(roles).groups.items():
        role_qual = qualified_mask.loc[idx]
        qual_idx = role_qual[role_qual].index
        if len(qual_idx) == 0:
            continue
        if len(qual_idx) == 1:
            out.loc[qual_idx] = 75
            continue
        ranks = values.loc[qual_idx].rank(pct=True, method="average")
        scaled = np.clip(np.round(ranks * 99.0), 1, 99).astype(int)
        out.loc[qual_idx] = scaled
    return out


def _infer_roles_and_metadata(
    players_raw: pd.DataFrame,
    metadata_csv: Path,
    people_csv: Path,
) -> pd.DataFrame:
    df = players_raw.copy()

    if people_csv.exists():
        people = pd.read_csv(people_csv, dtype=str)
        people = people[["identifier", "name", "key_cricinfo"]].drop_duplicates(
            subset=["identifier"]
        ).rename(columns={"identifier": "cricsheet_id", "name": "register_name"})
        df = df.merge(people, on="cricsheet_id", how="left")
    else:
        df["register_name"] = df["name"]
        df["key_cricinfo"] = None

    df["display_name"] = df["register_name"].fillna(df["name"])

    df["inferred_bowling_type"] = np.where(
        df["balls_bowled"] >= 60,
        np.where(
            (df["mid_balls_bowled"] / df["balls_bowled"].clip(lower=1)) > 0.62,
            "spin",
            "pace",
        ),
        "none",
    )

    def _infer_role(row: pd.Series) -> str:
        bat_inn = row["total_bat_innings"]
        open_inn = row["open_innings"]
        balls_bowl = row["balls_bowled"]
        stumpings = row["stumpings"]
        catches = row["catches"]

        if stumpings >= 2 or (balls_bowl == 0 and catches >= 12 and bat_inn >= 10):
            return "wk"
        if balls_bowl >= 240 and bat_inn >= 15:
            return "all_rounder"
        if balls_bowl >= 240:
            return row["inferred_bowling_type"] if row["inferred_bowling_type"] != "none" else "pace"
        if bat_inn >= 5 and (open_inn / max(bat_inn, 1)) >= 0.45:
            return "opener"
        return "middle_order"

    df["inferred_role"] = df.apply(_infer_role, axis=1)
    df["batting_hand"] = None
    df["bowling_style"] = None
    df["bowling_type"] = df["inferred_bowling_type"]
    df["primary_role"] = df["inferred_role"]
    df["metadata_source"] = "cricsheet_inferred"

    if metadata_csv.exists():
        meta = pd.read_csv(metadata_csv, dtype=str)
        meta = meta.drop_duplicates(subset=["cricsheet_id"]).set_index("cricsheet_id")
        for pid, mrow in meta.iterrows():
            mask = df["cricsheet_id"] == pid
            if not mask.any():
                continue
            df.loc[mask, "metadata_source"] = "csv"
            for col in ("batting_hand", "bowling_style", "bowling_type", "primary_role"):
                val = mrow.get(col)
                if pd.notna(val) and str(val).strip():
                    df.loc[mask, col] = str(val).strip()

    return df


def compute_ratings(
    fmt: str = "T20",
    data_dir: Path = DEFAULT_DATA_DIR,
    metadata_csv: Path = DEFAULT_METADATA_PATH,
    formulas_path: Path = DEFAULT_FORMULAS_PATH,
    min_bat_innings: int | None = None,
    min_bowl_balls: int | None = None,
    below_threshold_mode: str | None = None,
) -> pd.DataFrame:
    fmt = fmt.upper()
    cfg = load_rating_config(formulas_path)
    incl_cfg = cfg.get("inclusion", {})
    fmt_cfg = cfg["formats"][fmt]
    thresh = fmt_cfg.get("thresholds", {})

    if min_bat_innings is None:
        min_bat_innings = int(thresh.get("min_bat_innings", 20))
    if min_bowl_balls is None:
        min_bowl_balls = int(thresh.get("min_bowl_balls", 300))
    if below_threshold_mode is None:
        below_threshold_mode = str(incl_cfg.get("below_threshold_mode", "exclude"))
    rookie_cap = int(incl_cfg.get("rookie_cap", 55))

    proc_dir = data_dir / "processed"
    raw_dir = data_dir / "raw"
    prefix = fmt.lower()

    balls = pd.read_parquet(proc_dir / f"{prefix}_balls.parquet")
    players_raw = pd.read_parquet(proc_dir / f"{prefix}_players_raw.parquet")
    players = _infer_roles_and_metadata(
        players_raw, metadata_csv=metadata_csv, people_csv=raw_dir / "people.csv"
    )

    # Apply inclusion thresholds (from config)
    meets_threshold = (players["total_bat_innings"] >= min_bat_innings) | (
        players["balls_bowled"] >= min_bowl_balls
    )
    players["is_rookie"] = ~meets_threshold
    if below_threshold_mode == "exclude":
        players = players[meets_threshold].copy()

    bowl_type_map = players.set_index("cricsheet_id")["bowling_type"].to_dict()
    balls["bowler_type"] = balls["bowler_id"].map(bowl_type_map).fillna("pace")

    legal = balls[balls["is_legal"]].copy()
    legal["is_boundary"] = legal["runs_batter"].isin([4, 6]).astype(int)
    legal["is_six"] = (legal["runs_batter"] == 6).astype(int)
    legal["is_dot"] = (legal["runs_total"] == 0).astype(int)
    legal["is_bowler_wicket"] = (
        legal["is_wicket"] & legal["wicket_kind"].isin(BOWLER_WICKET_KINDS)
    ).astype(int)
    legal["is_batter_out"] = legal["is_wicket"].astype(int)

    ctx = (
        legal.groupby(["competition", "season_year", "phase"], as_index=False)
        .agg(
            ctx_rpb=("runs_batter", "mean"),
            ctx_conc_pb=("runs_total", "mean"),
            ctx_bndry=("is_boundary", "mean"),
            ctx_dot=("is_dot", "mean"),
            ctx_wkt=("is_bowler_wicket", "mean"),
            ctx_out=("is_batter_out", "mean"),
        )
    )
    legal = legal.merge(ctx, on=["competition", "season_year", "phase"], how="left")
    legal["bat_raa"] = legal["runs_batter"] - legal["ctx_rpb"]
    legal["bat_baa"] = legal["is_boundary"] - legal["ctx_bndry"]
    legal["bat_oaa"] = legal["ctx_out"] - legal["is_batter_out"]
    legal["bowl_raa"] = legal["ctx_conc_pb"] - legal["runs_total"]
    legal["bowl_daa"] = legal["is_dot"] - legal["ctx_dot"]
    legal["bowl_waa"] = legal["is_bowler_wicket"] - legal["ctx_wkt"]

    bat_all = legal.groupby("batter_id").agg(
        bat_balls=("is_legal", "count"),
        bat_runs=("runs_batter", "sum"),
        bat_outs=("is_batter_out", "sum"),
        bat_boundaries=("is_boundary", "sum"),
        bat_raa=("bat_raa", "mean"),
        bat_baa=("bat_baa", "mean"),
        bat_six_rate=("is_six", "mean"),
        bat_oaa=("bat_oaa", "mean"),
    )
    bat_mid = (
        legal[legal["phase"] == "middle"]
        .groupby("batter_id")
        .agg(mid_balls=("is_legal", "count"), mid_oaa=("bat_oaa", "mean"), mid_raa=("bat_raa", "mean"))
    )
    bat_pace = (
        legal[legal["bowler_type"] == "pace"]
        .groupby("batter_id")
        .agg(
            pace_balls=("is_legal", "count"),
            pace_runs=("runs_batter", "sum"),
            pace_raa=("bat_raa", "mean"),
        )
    )
    bat_spin = (
        legal[legal["bowler_type"] == "spin"]
        .groupby("batter_id")
        .agg(
            spin_balls=("is_legal", "count"),
            spin_runs=("runs_batter", "sum"),
            spin_raa=("bat_raa", "mean"),
        )
    )
    bat_clutch = (
        legal[(legal["phase"] == "death") | ((legal["innings"] == 2) & (legal["over"] >= 14))]
        .groupby("batter_id")
        .agg(
            clutch_balls=("is_legal", "count"),
            clutch_runs=("runs_batter", "sum"),
            clutch_raa=("bat_raa", "mean"),
        )
    )

    max_year = int(legal["season_year"].max())
    bat_recent = (
        legal[legal["season_year"] >= max_year - 1]
        .groupby("batter_id")
        .agg(rec_bat_balls=("is_legal", "count"), rec_bat_raa=("bat_raa", "mean"))
    )

    bowl_all = legal.groupby("bowler_id").agg(
        bowl_balls=("is_legal", "count"),
        bowl_runs=("runs_total", "sum"),
        bowl_wickets=("is_bowler_wicket", "sum"),
        bowl_waa=("bowl_waa", "mean"),
        bowl_raa=("bowl_raa", "mean"),
        bowl_daa=("bowl_daa", "mean"),
    )
    bowl_pp = (
        legal[legal["phase"] == "powerplay"]
        .groupby("bowler_id")
        .agg(
            pp_balls=("is_legal", "count"),
            pp_runs=("runs_total", "sum"),
            pp_raa=("bowl_raa", "mean"),
            pp_waa=("bowl_waa", "mean"),
        )
    )
    bowl_death = (
        legal[legal["phase"] == "death"]
        .groupby("bowler_id")
        .agg(
            death_balls=("is_legal", "count"),
            death_runs=("runs_total", "sum"),
            death_raa=("bowl_raa", "mean"),
            death_waa=("bowl_waa", "mean"),
        )
    )
    bowl_recent = (
        legal[legal["season_year"] >= max_year - 1]
        .groupby("bowler_id")
        .agg(rec_bowl_balls=("is_legal", "count"), rec_bowl_raa=("bowl_raa", "mean"))
    )

    df = players.set_index("cricsheet_id")
    for part in (
        bat_all,
        bat_mid,
        bat_pace,
        bat_spin,
        bat_clutch,
        bat_recent,
        bowl_all,
        bowl_pp,
        bowl_death,
        bowl_recent,
    ):
        df = df.join(part, how="left")

    df["bat_balls"] = df["bat_balls"].fillna(0).astype(int)
    df["bowl_balls"] = df["bowl_balls"].fillna(0).astype(int)

    bat_qual = df["bat_balls"] >= 100
    bowl_qual = df["bowl_balls"] >= 100
    roles = df["primary_role"]

    raw_power = _shrink(df["bat_baa"] + 0.5 * df["bat_six_rate"], df["bat_balls"], 200)
    raw_tempo = _shrink(df["bat_raa"], df["bat_balls"], 200)
    raw_consistency = _shrink(df["bat_oaa"] * 12.0 + df["bat_raa"], df["bat_balls"], 200)
    raw_anchor = _shrink(df["mid_oaa"] * 12.0 + 0.5 * df["mid_raa"], df["mid_balls"], 150)
    raw_vs_pace = _shrink(df["pace_raa"], df["pace_balls"], 120)
    raw_vs_spin = _shrink(df["spin_raa"], df["spin_balls"], 120)
    raw_clutch = _shrink(df["clutch_raa"], df["clutch_balls"], 80)

    raw_wicket = _shrink(df["bowl_waa"], df["bowl_balls"], 180)
    raw_control = _shrink(df["bowl_raa"] + 0.5 * df["bowl_daa"], df["bowl_balls"], 180)
    raw_pp = _shrink(df["pp_raa"] + 4.0 * df["pp_waa"], df["pp_balls"], 100)
    raw_death = _shrink(df["death_raa"] + 4.0 * df["death_waa"], df["death_balls"], 100)

    df["bat_power"] = _to_role_percentile(raw_power, roles, bat_qual, 30)
    df["bat_tempo"] = _to_role_percentile(raw_tempo, roles, bat_qual, 30)
    df["bat_consistency"] = _to_role_percentile(raw_consistency, roles, bat_qual, 30)
    df["bat_anchor"] = _to_role_percentile(raw_anchor, roles, bat_qual, 30)
    df["bat_vs_pace"] = _to_role_percentile(raw_vs_pace, roles, bat_qual, 30)
    df["bat_vs_spin"] = _to_role_percentile(raw_vs_spin, roles, bat_qual, 30)
    df["bat_clutch"] = _to_role_percentile(raw_clutch, roles, bat_qual, 30)

    df["bowl_wicket_taking"] = _to_role_percentile(raw_wicket, roles, bowl_qual, 25)
    df["bowl_control"] = _to_role_percentile(raw_control, roles, bowl_qual, 25)
    df["bowl_powerplay"] = _to_role_percentile(raw_pp, roles, bowl_qual, 25)
    df["bowl_death"] = _to_role_percentile(raw_death, roles, bowl_qual, 25)
    if fmt == "TEST" and "bowl_matches" in df.columns:
        workload = df["bowl_balls"] / df["bowl_matches"].clip(lower=1)
        qual_mean = workload[bowl_qual].mean() if bowl_qual.any() else 0.0
        raw_stamina = _shrink(workload - qual_mean, df["bowl_balls"], 240)
        df["bowl_stamina"] = _to_role_percentile(raw_stamina, roles, bowl_qual, 30)
    else:
        df["bowl_stamina"] = 50

    total_matches_proxy = (df["bat_balls"] + df["bowl_balls"]).clip(lower=60)
    raw_fielding = _shrink(df["catches"] / (total_matches_proxy / 24.0), total_matches_proxy, 200)
    df["fielding"] = _to_role_percentile(
        raw_fielding, roles, (df["bat_balls"] + df["bowl_balls"]) >= 120, 45
    )

    wk_mask = df["primary_role"] == "wk"
    raw_keeping = df["stumpings"] * 3.0 + df["catches"] * 0.5
    df["keeping"] = _to_role_percentile(raw_keeping, roles, wk_mask, 0)
    df.loc[wk_mask, "keeping"] = np.clip(df.loc[wk_mask, "keeping"], 60, 99)

    rec_score = _shrink(df["rec_bat_raa"], df["rec_bat_balls"], 120) + _shrink(
        df["rec_bowl_raa"], df["rec_bowl_balls"], 120
    )
    df["form"] = _to_role_percentile(rec_score, roles, bat_qual | bowl_qual, 50)

    # Cap rookie ratings if below_threshold_mode == "rookie"
    attr_cols = [
        "bat_power", "bat_tempo", "bat_consistency", "bat_anchor",
        "bat_vs_pace", "bat_vs_spin", "bat_clutch",
        "bowl_wicket_taking", "bowl_control", "bowl_powerplay", "bowl_death", "bowl_stamina",
        "fielding", "keeping", "form",
    ]
    if below_threshold_mode == "rookie":
        rookie_mask = df["is_rookie"]
        for col in attr_cols:
            df.loc[rookie_mask, col] = np.minimum(df.loc[rookie_mask, col], rookie_cap)

    # Build raw_stats dict per player
    def _build_raw_stats(r: pd.Series) -> dict[str, Any]:
        bb = int(r["bat_balls"])
        bw = int(r["bowl_balls"])
        outs = int(r["bat_outs"]) if pd.notna(r["bat_outs"]) else 0
        wkts = int(r["bowl_wickets"]) if pd.notna(r["bowl_wickets"]) else 0
        pace_b = int(r["pace_balls"]) if pd.notna(r["pace_balls"]) else 0
        spin_b = int(r["spin_balls"]) if pd.notna(r["spin_balls"]) else 0
        clutch_b = int(r["clutch_balls"]) if pd.notna(r["clutch_balls"]) else 0
        pp_b = int(r["pp_balls"]) if pd.notna(r["pp_balls"]) else 0
        death_b = int(r["death_balls"]) if pd.notna(r["death_balls"]) else 0
        matches = int(r["bowl_matches"]) if pd.notna(r.get("bowl_matches")) and r["bowl_matches"] > 0 else 1

        return {
            "bat_innings": int(r["total_bat_innings"]),
            "bat_runs": int(r["bat_runs"]) if pd.notna(r["bat_runs"]) else 0,
            "bat_balls": bb,
            "boundary_rate_pct": round((float(r["bat_boundaries"]) / bb) * 100.0, 1) if bb > 0 else 0.0,
            "strike_rate": round((float(r["bat_runs"]) / bb) * 100.0, 1) if bb > 0 else 0.0,
            "batting_avg": round(float(r["bat_runs"]) / max(outs, 1), 1) if bb > 0 else 0.0,
            "vs_pace_sr": round((float(r["pace_runs"]) / pace_b) * 100.0, 1) if pace_b > 0 else 0.0,
            "vs_spin_sr": round((float(r["spin_runs"]) / spin_b) * 100.0, 1) if spin_b > 0 else 0.0,
            "clutch_sr": round((float(r["clutch_runs"]) / clutch_b) * 100.0, 1) if clutch_b > 0 else 0.0,
            "bowl_balls": bw,
            "bowl_wickets": wkts,
            "economy": round((float(r["bowl_runs"]) / bw) * 6.0, 2) if bw > 0 else 0.0,
            "bowling_sr": round(bw / wkts, 1) if wkts > 0 else 0.0,
            "pp_economy": round((float(r["pp_runs"]) / pp_b) * 6.0, 2) if pp_b > 0 else 0.0,
            "death_economy": round((float(r["death_runs"]) / death_b) * 6.0, 2) if death_b > 0 else 0.0,
            "balls_per_match": round(bw / matches, 1) if bw > 0 else 0.0,
            "catches": int(r["catches"]),
        }

    df["raw_stats"] = df.apply(_build_raw_stats, axis=1)

    formulas = fmt_cfg["roles"]

    def _calc_overalls(row: pd.Series) -> dict[str, int]:
        res: dict[str, int] = {}
        for role, weights in formulas.items():
            total_w = sum(weights.values())
            score = sum(float(row[attr]) * w for attr, w in weights.items()) / total_w
            val = int(np.clip(round(score), 1, 99))
            if below_threshold_mode == "rookie" and row["is_rookie"]:
                val = min(val, rookie_cap)
            res[role] = val
        return res

    df["overall_by_role"] = df.apply(_calc_overalls, axis=1)
    df["primary_overall"] = df.apply(
        lambda r: r["overall_by_role"].get(r["primary_role"], 50), axis=1
    )

    ar_cfg = cfg.get("auction_roles", {})
    wk_min_keeping = int(ar_cfg.get("wk_min_keeping", 40))
    ar_min_bat = int(ar_cfg.get("all_rounder_min_bat_overall", 50))
    ar_min_bowl = int(ar_cfg.get("all_rounder_min_bowl_overall", 50))
    ar_min_bat_balls = int(ar_cfg.get("all_rounder_min_bat_balls", 120))
    ar_min_bowl_balls = int(ar_cfg.get("all_rounder_min_bowl_balls", 180))

    def _derive_auction_role(row: pd.Series) -> str:
        role_norm = str(row["primary_role"]).strip().lower()
        btype = str(row["bowling_type"]).strip().lower()
        if role_norm == "wk" or int(row["keeping"]) >= wk_min_keeping:
            return "WICKETKEEPER"
        bat_ovr = int(row["overall_by_role"].get("middle_order", row["primary_overall"]))
        bowl_ovr = int(
            row["overall_by_role"].get("pace" if btype != "spin" else "spin", row["primary_overall"])
        )
        if role_norm == "all_rounder" or (
            bat_ovr >= ar_min_bat
            and bowl_ovr >= ar_min_bowl
            and int(row["balls_faced"]) >= ar_min_bat_balls
            and int(row["balls_bowled"]) >= ar_min_bowl_balls
        ):
            return "ALL_ROUNDER"
        if role_norm == "opener":
            return "OPENER"
        if role_norm == "middle_order":
            return "MIDDLE_ORDER"
        if role_norm == "spin" or btype == "spin":
            return "SPIN"
        if role_norm == "pace" or btype == "pace":
            return "PACE"
        return "MIDDLE_ORDER"

    df["auction_role"] = df.apply(_derive_auction_role, axis=1)

    out_df = df.reset_index()
    out_path = proc_dir / f"{prefix}_ratings.parquet"
    out_df.to_parquet(out_path, index=False)

    role_counts = out_df["primary_role"].value_counts().to_dict()
    set_counts = out_df["auction_role"].value_counts().to_dict()
    print(f"[{fmt}] Qualified pool: {len(out_df):,} players | Role counts: {role_counts}")
    print(f"[{fmt}] Auction set counts: {set_counts}")
    return out_df


def compute_t20_ratings(**kwargs: Any) -> pd.DataFrame:
    return compute_ratings(fmt="T20", **kwargs)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--format", default="T20", choices=["T20", "ODI", "TEST"])
    args = parser.parse_args()
    compute_ratings(args.format)
