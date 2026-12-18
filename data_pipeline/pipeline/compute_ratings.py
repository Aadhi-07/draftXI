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
DEFAULT_OVERRIDES_PATH = Path(__file__).resolve().parent.parent / "role_overrides.csv"
DEFAULT_BACKEND_DATA_DIR = (
    Path(__file__).resolve().parent.parent.parent / "backend" / "data"
)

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

    # --- Current-window (24m & 18m) & career stats for role classification + prominence ---
    pool_cfg = cfg.get("auction_pool", {})
    rc_cfg = cfg.get("role_classification", {}).get(fmt, {})
    class_months = int(pool_cfg.get("classification_window_months", 24))
    active_months = int(pool_cfg.get("active_window_months", 18))

    if "match_date" in balls.columns:
        balls_dt = balls.copy()
        balls_dt["_dt"] = pd.to_datetime(balls_dt["match_date"], errors="coerce")
        max_dt = balls_dt["_dt"].max()
        cutoff_24m = max_dt - pd.DateOffset(months=class_months)
        cutoff_18m = max_dt - pd.DateOffset(months=active_months)
        balls_24m = balls_dt[balls_dt["_dt"] >= cutoff_24m]
        balls_18m = balls_dt[balls_dt["_dt"] >= cutoff_18m]
    else:
        max_yr = int(balls["season_year"].max())
        balls_24m = balls[balls["season_year"] >= max_yr - 1]
        balls_18m = balls[balls["season_year"] >= max_yr - 1]

    # Active matches in 18m and 24m (batted or bowled)
    m_bat_18 = balls_18m[["match_id", "batter_id"]].rename(columns={"batter_id": "pid"})
    m_bwl_18 = balls_18m[["match_id", "bowler_id"]].rename(columns={"bowler_id": "pid"})
    matches_18m_map = (
        pd.concat([m_bat_18, m_bwl_18]).drop_duplicates().groupby("pid")["match_id"].count().to_dict()
    )

    m_bat_24 = balls_24m[["match_id", "batter_id"]].rename(columns={"batter_id": "pid"})
    m_bwl_24 = balls_24m[["match_id", "bowler_id"]].rename(columns={"bowler_id": "pid"})
    matches_24m_map = (
        pd.concat([m_bat_24, m_bwl_24]).drop_duplicates().groupby("pid")["match_id"].count().to_dict()
    )

    # Recent 24m batting innings, runs, opener/middle position shares
    legal_24m = balls_24m[balls_24m["is_legal"]].copy()
    if "batter_pos" in balls_24m.columns:
        inn_pos = (
            balls_24m.groupby(["match_id", "innings", "batter_id"], as_index=False)["batter_pos"]
            .min()
        )
    else:
        inn_pos = (
            balls_24m.groupby(["match_id", "innings", "batter_id"], as_index=False)["over"]
            .min()
            .assign(batter_pos=lambda x: np.where(x["over"] == 0, 1, 4))
        )
    inn_pos["is_open"] = inn_pos["batter_pos"].isin([1, 2]).astype(int)
    inn_pos["is_mid"] = inn_pos["batter_pos"].isin([3, 4, 5, 6, 7]).astype(int)
    bat_pos_24m = inn_pos.groupby("batter_id").agg(
        recent_innings_24m=("match_id", "count"),
        recent_open_24m=("is_open", "sum"),
        recent_mid_24m=("is_mid", "sum"),
    )
    bat_runs_24m = legal_24m.groupby("batter_id")["runs_batter"].sum().rename("recent_runs_24m")

    # Recent 24m bowling balls & wickets
    legal_24m["is_bwl_wkt"] = (
        legal_24m["is_wicket"] & legal_24m["wicket_kind"].isin(BOWLER_WICKET_KINDS)
    ).astype(int)
    bwl_24m = legal_24m.groupby("bowler_id").agg(
        recent_balls_24m=("is_legal", "count"),
        recent_wickets_24m=("is_bwl_wkt", "sum"),
    )

    # Recent 24m stumpings / catches
    stump_24m = (
        balls_24m[balls_24m["wicket_kind"] == "stumped"]
        .groupby("fielder_id")["match_id"]
        .count()
        .to_dict()
        if "fielder_id" in balls_24m.columns
        else {}
    )
    catch_24m = (
        balls_24m[balls_24m["wicket_kind"] == "caught"]
        .groupby("fielder_id")["match_id"]
        .count()
        .to_dict()
        if "fielder_id" in balls_24m.columns
        else {}
    )

    overrides: dict[str, str] = {}
    if DEFAULT_OVERRIDES_PATH.exists():
        ov_df = pd.read_csv(DEFAULT_OVERRIDES_PATH, dtype=str)
        for _, ov_row in ov_df.iterrows():
            cid = str(ov_row.get("cricsheet_id", "")).strip()
            arole = str(ov_row.get("auction_role", "")).strip().upper()
            if cid and arole in {"OPENER", "MIDDLE_ORDER", "WICKETKEEPER", "ALL_ROUNDER", "PACE", "SPIN"}:
                overrides[cid] = arole

    # Cross-format fame & activity aggregation (IPL + T20I + ODI + Test)
    fame_cfg = cfg.get("fame_filter", {})
    fame_active_m = int(fame_cfg.get("active_window_months", 18))
    min_active_any = int(fame_cfg.get("min_active_matches_any_format", 8))
    min_intl_caps = int(fame_cfg.get("min_intl_caps", 25))
    min_ipl = int(fame_cfg.get("min_ipl_matches", 30))
    req_latest_ipl = bool(fame_cfg.get("require_latest_ipl_season", True))
    fw = fame_cfg.get("fame_weights", {})
    w_caps = float(fw.get("intl_caps", 0.35))
    w_ipl = float(fw.get("ipl_matches", 0.25))
    w_rec = float(fw.get("recent_24m", 0.20))
    w_ovr = float(fw.get("overall", 0.20))

    intl_caps_map: dict[str, int] = {}
    ipl_matches_map: dict[str, int] = {}
    latest_ipl_map: dict[str, int] = {}
    country_map: dict[str, str] = {}
    ipl_team_map: dict[str, str] = {}
    global_max_ipl_year = 0

    for pfx in ("t20", "odi", "test"):
        pr_path = proc_dir / f"{pfx}_players_raw.parquet"
        if not pr_path.exists():
            continue
        pr_df = pd.read_parquet(pr_path)
        for _, prow in pr_df.iterrows():
            cid_p = str(prow["cricsheet_id"])
            intl_caps_map[cid_p] = intl_caps_map.get(cid_p, 0) + int(prow.get("intl_matches", 0) or 0)
            ipl_m = int(prow.get("ipl_matches", 0) or 0)
            ipl_matches_map[cid_p] = ipl_matches_map.get(cid_p, 0) + ipl_m
            ly = int(prow.get("latest_ipl_year", 0) or 0)
            if ly > latest_ipl_map.get(cid_p, 0):
                latest_ipl_map[cid_p] = ly
            if ly > global_max_ipl_year:
                global_max_ipl_year = ly
            ctry = prow.get("country")
            if pd.notna(ctry) and str(ctry).strip():
                country_map[cid_p] = str(ctry).strip()
            it = prow.get("ipl_team")
            if pd.notna(it) and str(it).strip():
                ipl_team_map[cid_p] = str(it).strip()

    # Active matches in last 18m across ANY format
    any_matches_18m: dict[str, set[str]] = {}
    for pfx in ("t20", "odi", "test"):
        b_path = proc_dir / f"{pfx}_balls.parquet"
        if not b_path.exists():
            continue
        bdf = pd.read_parquet(b_path, columns=["match_id", "match_date", "batter_id", "bowler_id"] if "match_date" in pd.read_parquet(b_path, columns=None).columns else None)
        if "match_date" in bdf.columns:
            bdf["_dt"] = pd.to_datetime(bdf["match_date"], errors="coerce")
            cut = bdf["_dt"].max() - pd.DateOffset(months=fame_active_m)
            bdf_18 = bdf[bdf["_dt"] >= cut]
        else:
            bdf_18 = bdf
        for col in ("batter_id", "bowler_id"):
            for pid_val, mid_val in zip(bdf_18[col], bdf_18["match_id"]):
                any_matches_18m.setdefault(str(pid_val), set()).add(str(mid_val))

    featured_ids: set[str] = set()
    featured_names: dict[str, str] = {}
    feat_path = DEFAULT_BACKEND_DATA_DIR / "featured_players.csv"
    if feat_path.exists():
        fdf = pd.read_csv(feat_path, dtype=str)
        for _, frow in fdf.iterrows():
            pid_f = str(frow.get("player_id", "")).strip()
            if pid_f:
                featured_ids.add(pid_f)
                fn = str(frow.get("full_name", "")).strip()
                if fn and fn.lower() != "nan":
                    featured_names[pid_f] = fn

    blocked_ids: set[str] = set()
    blk_path = DEFAULT_BACKEND_DATA_DIR / "blocked_players.csv"
    if blk_path.exists():
        bdf_csv = pd.read_csv(blk_path, dtype=str)
        for _, brow in bdf_csv.iterrows():
            pid_b = str(brow.get("player_id", "")).strip()
            if pid_b:
                blocked_ids.add(pid_b)

    for cid_fn, full_n in featured_names.items():
        if cid_fn in df.index:
            df.loc[cid_fn, "display_name"] = full_n

    df["country"] = [country_map.get(str(cid)) or ipl_team_map.get(str(cid)) for cid in df.index]

    unclassified_bowlers: list[str] = []

    def _classify_row(r: pd.Series) -> str:
        cid = str(r.name)
        if cid in overrides:
            return overrides[cid]

        rec_inn = int(bat_pos_24m.loc[cid, "recent_innings_24m"]) if cid in bat_pos_24m.index else 0
        rec_open = int(bat_pos_24m.loc[cid, "recent_open_24m"]) if cid in bat_pos_24m.index else 0
        rec_mid = int(bat_pos_24m.loc[cid, "recent_mid_24m"]) if cid in bat_pos_24m.index else 0
        rec_runs = int(bat_runs_24m.get(cid, 0))
        rec_balls_bwl = int(bwl_24m.loc[cid, "recent_balls_24m"]) if cid in bwl_24m.index else 0
        rec_wkts = int(bwl_24m.loc[cid, "recent_wickets_24m"]) if cid in bwl_24m.index else 0
        rec_stump = int(stump_24m.get(cid, 0))
        rec_catch = int(catch_24m.get(cid, 0))

        car_runs = int(r["bat_runs"]) if pd.notna(r.get("bat_runs")) else 0
        car_wkts = int(r["bowl_wickets"]) if pd.notna(r.get("bowl_wickets")) else 0
        btype = str(r.get("bowling_type", "none")).strip().lower()
        is_designated_wk = str(r.get("primary_role", "")).lower() == "wk" or rec_stump >= 1 or (
            rec_balls_bwl == 0 and rec_catch >= 5
        )

        # 1. WICKETKEEPER
        if is_designated_wk and rec_inn >= int(rc_cfg.get("wk_min_innings", 15)):
            return "WICKETKEEPER"

        # 2. ALL_ROUNDER
        if (
            car_runs >= int(rc_cfg.get("ar_career_runs", 1000))
            and car_wkts >= int(rc_cfg.get("ar_career_wickets", 50))
            and rec_inn >= 1
            and rec_balls_bwl >= 1
        ):
            return "ALL_ROUNDER"

        # 3. Batting roles (non-keepers)
        if not is_designated_wk and rec_inn > 0:
            if (
                rec_inn >= int(rc_cfg.get("opener_min_innings", 15))
                and rec_runs >= int(rc_cfg.get("opener_min_runs", 400))
                and (rec_open / rec_inn) >= float(rc_cfg.get("opener_min_pct", 0.60))
            ):
                return "OPENER"
            if (
                rec_inn >= int(rc_cfg.get("middle_min_innings", 15))
                and rec_runs >= int(rc_cfg.get("middle_min_runs", 400))
                and (rec_mid / rec_inn) >= float(rc_cfg.get("middle_min_pct", 0.60))
            ):
                return "MIDDLE_ORDER"

        # 4. Pure bowlers
        meets_bowl = (
            car_wkts >= int(rc_cfg.get("bowler_career_wickets", 50))
            or rec_wkts >= int(rc_cfg.get("bowler_recent_wickets", 20))
        ) and rec_balls_bwl >= int(rc_cfg.get("bowler_recent_balls", 300))
        if meets_bowl:
            if btype == "spin":
                return "SPIN"
            if btype == "pace":
                return "PACE"
            unclassified_bowlers.append(f"{r['display_name']} ({cid})")
            return "unclassified"

        return "unclassified"

    df["auction_role"] = df.apply(_classify_row, axis=1)

    def _enrich_raw_stats(r: pd.Series) -> dict[str, Any]:
        cid = str(r.name)
        base = dict(r["raw_stats"])
        m18 = int(matches_18m_map.get(cid, 0))
        m24 = int(matches_24m_map.get(cid, 0))
        rec_inn = int(bat_pos_24m.loc[cid, "recent_innings_24m"]) if cid in bat_pos_24m.index else 0
        rec_open = int(bat_pos_24m.loc[cid, "recent_open_24m"]) if cid in bat_pos_24m.index else 0
        rec_mid = int(bat_pos_24m.loc[cid, "recent_mid_24m"]) if cid in bat_pos_24m.index else 0
        rec_runs = int(bat_runs_24m.get(cid, 0))
        rec_balls_bwl = int(bwl_24m.loc[cid, "recent_balls_24m"]) if cid in bwl_24m.index else 0
        rec_wkts = int(bwl_24m.loc[cid, "recent_wickets_24m"]) if cid in bwl_24m.index else 0
        ovr = int(r["primary_overall"])
        prominence = round(0.7 * ovr + 0.3 * min(100.0, m24 * 4.0), 2)
        intl_caps = int(intl_caps_map.get(cid, 0))
        ipl_m = int(ipl_matches_map.get(cid, 0))
        played_latest_ipl = global_max_ipl_year > 0 and latest_ipl_map.get(cid, 0) >= global_max_ipl_year
        m18_any = len(any_matches_18m.get(cid, set()))
        ctry = country_map.get(cid) or ipl_team_map.get(cid)
        is_wl = cid in featured_ids
        is_blk = cid in blocked_ids
        missing_meta = not ctry or not str(r.get("display_name", "")).strip()

        active_ok = m18_any >= min_active_any
        famous_ok = (intl_caps >= min_intl_caps) or (
            ipl_m >= min_ipl and (played_latest_ipl or not req_latest_ipl)
        )
        is_fame_eligible = (not is_blk) and (not missing_meta) and (
            is_wl or (active_ok and famous_ok)
        )
        fame_score = round(
            w_caps * min(100.0, intl_caps * 1.0)
            + w_ipl * min(100.0, ipl_m * 0.67)
            + w_rec * min(100.0, m24 * 4.0)
            + w_ovr * ovr,
            2,
        )

        base.update(
            {
                "matches_18m": m18,
                "matches_18m_any": m18_any,
                "matches_24m": m24,
                "recent_innings_24m": rec_inn,
                "recent_open_24m": rec_open,
                "recent_mid_24m": rec_mid,
                "recent_runs_24m": rec_runs,
                "recent_balls_bowled_24m": rec_balls_bwl,
                "recent_wickets_24m": rec_wkts,
                "career_runs": int(r["bat_runs"]) if pd.notna(r.get("bat_runs")) else 0,
                "career_wickets": int(r["bowl_wickets"]) if pd.notna(r.get("bowl_wickets")) else 0,
                "intl_caps": intl_caps,
                "ipl_matches": ipl_m,
                "played_latest_ipl": played_latest_ipl,
                "country": ctry,
                "is_whitelisted": is_wl,
                "is_blocked": is_blk,
                "missing_metadata": missing_meta,
                "is_fame_eligible": is_fame_eligible,
                "fame_score": fame_score,
                "prominence": prominence,
            }
        )
        return base

    df["raw_stats"] = df.apply(_enrich_raw_stats, axis=1)

    profiles_path = DEFAULT_BACKEND_DATA_DIR / "player_profiles.json"
    if profiles_path.exists():
        import json as _json

        profiles_map = _json.loads(profiles_path.read_text(encoding="utf-8"))
        img_col: list[str | None] = []
        cat_col: list[str | None] = []
        for cid_idx, row_vals in df.iterrows():
            cid_str = str(cid_idx)
            prof = profiles_map.get(cid_str)
            if isinstance(prof, dict):
                if prof.get("full_name"):
                    df.loc[cid_idx, "display_name"] = prof["full_name"]
                if prof.get("country"):
                    df.loc[cid_idx, "country"] = prof["country"]
                if prof.get("batting_hand"):
                    df.loc[cid_idx, "batting_hand"] = prof["batting_hand"]
                if prof.get("bowling_style"):
                    df.loc[cid_idx, "bowling_style"] = prof["bowling_style"]
                if prof.get("metadata_source") == "curated_2026":
                    df.loc[cid_idx, "primary_role"] = prof["primary_role"]
                    df.loc[cid_idx, "auction_role"] = prof["auction_role"]
                    df.loc[cid_idx, "bowling_type"] = prof["bowling_type"]
                img_col.append(prof.get("image_url"))
                cat_col.append(prof.get("player_category"))
                rs = dict(df.loc[cid_idx, "raw_stats"])
                p_stats = prof.get("stats") or {}
                if p_stats:
                    rs["ipl"] = p_stats.get("ipl")
                    rs["t20i"] = p_stats.get("t20i")
                    rs["t20_overall"] = p_stats.get("t20_overall")
                    rs["stats_season_label"] = prof.get("stats_season_label")
                df.at[cid_idx, "raw_stats"] = rs
            else:
                img_col.append(None)
                cat_col.append(None)
        df["image_url"] = img_col
        df["player_category"] = cat_col
    else:
        df["image_url"] = None
        df["player_category"] = None

    df["prominence"] = df["raw_stats"].apply(lambda s: s["prominence"])

    out_df = df.reset_index()
    out_path = proc_dir / f"{prefix}_ratings.parquet"
    out_df.to_parquet(out_path, index=False)

    role_counts = out_df["primary_role"].value_counts().to_dict()
    set_counts = out_df["auction_role"].value_counts().to_dict()
    print(f"[{fmt}] Qualified pool: {len(out_df):,} players | Role counts: {role_counts}")
    print(f"[{fmt}] Auction set counts: {set_counts}")
    if unclassified_bowlers:
        print(f"[{fmt}] Unclassified bowlers missing bowling_type ({len(unclassified_bowlers)}): {unclassified_bowlers[:25]}")

    for set_name in ("OPENER", "MIDDLE_ORDER", "WICKETKEEPER", "ALL_ROUNDER", "PACE", "SPIN"):
        sub = out_df[out_df["auction_role"] == set_name].sort_values("prominence", ascending=False).head(15)
        print(f"\n[{fmt}] Top {len(sub)} in {set_name}:")
        for _, pr in sub.iterrows():
            rs = pr["raw_stats"]
            print(
                f"  - {pr['display_name']} | OVR {pr['primary_overall']} | Prom {rs['prominence']} | "
                f"M24 {rs['matches_24m']} | Inn24 {rs['recent_innings_24m']} | R24 {rs['recent_runs_24m']} | "
                f"W24 {rs['recent_wickets_24m']} | B24 {rs['recent_balls_bowled_24m']}"
            )
    return out_df


def compute_t20_ratings(**kwargs: Any) -> pd.DataFrame:
    return compute_ratings(fmt="T20", **kwargs)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--format", default="T20", choices=["T20", "ODI", "TEST"])
    args = parser.parse_args()
    compute_ratings(args.format)
