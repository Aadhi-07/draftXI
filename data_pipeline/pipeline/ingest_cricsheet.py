import argparse
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import yaml

DEFAULT_FORMULAS_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "backend"
    / "app"
    / "config"
    / "rating_formulas.yaml"
)

CRICSHEET_SOURCES = {
    "T20": {
        "ipl": "https://cricsheet.org/downloads/ipl_json.zip",
        "t20i": "https://cricsheet.org/downloads/t20s_male_json.zip",
    },
    "ODI": {
        "odi": "https://cricsheet.org/downloads/odis_male_json.zip",
    },
    "TEST": {
        "test": "https://cricsheet.org/downloads/tests_male_json.zip",
    },
}
PEOPLE_REGISTER_URL = "https://cricsheet.org/register/people.csv"

FULL_MEMBER_TEAMS = {
    "India",
    "Australia",
    "England",
    "South Africa",
    "New Zealand",
    "Pakistan",
    "West Indies",
    "Sri Lanka",
    "Bangladesh",
    "Afghanistan",
    "Ireland",
    "Zimbabwe",
}

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _phase_for_over(fmt: str, over: int) -> str:
    if fmt == "T20":
        if over < 6:
            return "powerplay"
        if over < 15:
            return "middle"
        return "death"
    if fmt == "ODI":
        if over < 10:
            return "powerplay"
        if over < 40:
            return "middle"
        return "death"
    # TEST: new ball (0-19 mod 80), middle (20-59), old ball (60-79)
    mod_over = over % 80
    if mod_over < 20:
        return "powerplay"
    if mod_over < 60:
        return "middle"
    return "death"


def download_file(url: str, dest: Path, refresh: bool = False) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not refresh:
        return dest
    print(f"Downloading {url} -> {dest} ...")
    with httpx.Client(follow_redirects=True, timeout=180.0) as client:
        resp = client.get(url)
        resp.raise_for_status()
        dest.write_bytes(resp.content)
    return dest


def parse_zip(
    zip_path: Path,
    fmt: str,
    competition: str,
    min_year: int = 2021,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    player_stats: dict[str, dict[str, Any]] = {}

    def _ensure_player(pid: str, name: str) -> dict[str, Any]:
        if pid not in player_stats:
            player_stats[pid] = {
                "cricsheet_id": pid,
                "name": name,
                "open_innings": 0,
                "total_bat_innings": 0,
                "stumpings": 0,
                "catches": 0,
                "balls_bowled": 0,
                "pp_balls_bowled": 0,
                "mid_balls_bowled": 0,
                "bowl_matches": 0,
                "intl_matches": 0,
                "ipl_matches": 0,
                "latest_ipl_year": 0,
                "country": None,
                "ipl_team": None,
            }
        return player_stats[pid]

    with zipfile.ZipFile(zip_path, "r") as zf:
        json_names = [n for n in zf.namelist() if n.endswith(".json")]
        for name in json_names:
            with zf.open(name) as f:
                match = json.load(io.TextIOWrapper(f, encoding="utf-8"))

            info = match.get("info", {})
            if info.get("gender") != "male":
                continue
            if competition in {"t20i", "odi", "test"}:
                teams = set(info.get("teams", []))
                if not teams.issubset(FULL_MEMBER_TEAMS):
                    continue
            dates = info.get("dates", [])
            if not dates:
                continue
            match_date = str(dates[0])[:10]
            year = int(match_date[:4])
            if year < min_year:
                continue

            registry: dict[str, str] = info.get("registry", {}).get("people", {})
            match_id = Path(name).stem
            bowled_in_match: set[str] = set()
            max_innings = 4 if fmt == "TEST" else 2

            for team_name, plist in (info.get("players") or {}).items():
                for pname in plist:
                    pid = registry.get(pname, pname)
                    pst = _ensure_player(pid, pname)
                    if competition in {"t20i", "odi", "test"}:
                        pst["intl_matches"] += 1
                        if team_name in FULL_MEMBER_TEAMS:
                            pst["country"] = team_name
                    elif competition == "ipl":
                        pst["ipl_matches"] += 1
                        pst["ipl_team"] = team_name
                        if year > int(pst["latest_ipl_year"]):
                            pst["latest_ipl_year"] = year

            for inn_idx, inning in enumerate(match.get("innings", []), start=1):
                if inn_idx > max_innings:
                    continue
                seen_batters: set[str] = set()
                opened_in_inn: set[str] = set()
                batter_pos_map: dict[str, int] = {}

                for over_obj in inning.get("overs", []):
                    over_num = int(over_obj["over"])
                    phase = _phase_for_over(fmt, over_num)
                    legal_ball_idx = 0

                    for delivery in over_obj.get("deliveries", []):
                        batter = delivery["batter"]
                        non_striker = delivery["non_striker"]
                        bowler = delivery["bowler"]

                        batter_id = registry.get(batter, batter)
                        non_striker_id = registry.get(non_striker, non_striker)
                        bowler_id = registry.get(bowler, bowler)

                        b_stat = _ensure_player(batter_id, batter)
                        _ensure_player(non_striker_id, non_striker)
                        bw_stat = _ensure_player(bowler_id, bowler)

                        if batter_id not in batter_pos_map:
                            batter_pos_map[batter_id] = len(batter_pos_map) + 1
                        if non_striker_id not in batter_pos_map:
                            batter_pos_map[non_striker_id] = len(batter_pos_map) + 1

                        if batter_id not in seen_batters:
                            seen_batters.add(batter_id)
                            b_stat["total_bat_innings"] += 1
                        if over_num == 0:
                            if batter_id not in opened_in_inn:
                                opened_in_inn.add(batter_id)
                                b_stat["open_innings"] += 1
                            if non_striker_id not in opened_in_inn:
                                opened_in_inn.add(non_striker_id)
                                player_stats[non_striker_id]["open_innings"] += 1

                        extras = delivery.get("extras", {})
                        is_wide = "wides" in extras
                        is_noball = "noballs" in extras
                        is_legal = not is_wide and not is_noball
                        if is_legal:
                            legal_ball_idx += 1
                            bw_stat["balls_bowled"] += 1
                            if bowler_id not in bowled_in_match:
                                bowled_in_match.add(bowler_id)
                                bw_stat["bowl_matches"] += 1
                            if phase == "powerplay":
                                bw_stat["pp_balls_bowled"] += 1
                            elif phase == "middle":
                                bw_stat["mid_balls_bowled"] += 1

                        runs = delivery.get("runs", {})
                        runs_batter = int(runs.get("batter", 0))
                        runs_extras = int(runs.get("extras", 0))
                        runs_total = int(runs.get("total", 0))

                        wickets = delivery.get("wickets", [])
                        is_wicket = len(wickets) > 0
                        wicket_kind = None
                        player_out_id = None
                        fielder_id = None

                        if is_wicket:
                            w = wickets[0]
                            wicket_kind = w.get("kind")
                            p_out = w.get("player_out")
                            player_out_id = registry.get(p_out, p_out) if p_out else None
                            fielders = w.get("fielders", [])
                            if fielders:
                                f_name = fielders[0].get("name")
                                if f_name:
                                    fielder_id = registry.get(f_name, f_name)
                                    f_stat = _ensure_player(fielder_id, f_name)
                                    if wicket_kind == "stumped":
                                        f_stat["stumpings"] += 1
                                    elif wicket_kind == "caught":
                                        f_stat["catches"] += 1

                        rows.append(
                            {
                                "match_id": match_id,
                                "match_date": match_date,
                                "competition": competition,
                                "season_year": year,
                                "innings": inn_idx,
                                "over": over_num,
                                "ball_in_over": legal_ball_idx,
                                "phase": phase,
                                "batter_id": batter_id,
                                "batter_name": batter,
                                "batter_pos": batter_pos_map[batter_id],
                                "bowler_id": bowler_id,
                                "bowler_name": bowler,
                                "runs_batter": runs_batter,
                                "runs_extras": runs_extras,
                                "runs_total": runs_total,
                                "is_wide": is_wide,
                                "is_noball": is_noball,
                                "is_legal": is_legal,
                                "is_wicket": is_wicket,
                                "wicket_kind": wicket_kind,
                                "player_out_id": player_out_id,
                                "fielder_id": fielder_id,
                            }
                        )

    return rows, player_stats


def ingest_format(
    fmt: str = "T20",
    data_dir: Path = DEFAULT_DATA_DIR,
    min_year: int | None = None,
    refresh: bool = False,
) -> tuple[Path, Path]:
    fmt = fmt.upper()
    if min_year is None:
        if DEFAULT_FORMULAS_PATH.exists():
            with open(DEFAULT_FORMULAS_PATH, encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
            min_year = int(cfg.get("inclusion", {}).get("min_year", {}).get(fmt, 2016))
        else:
            min_year = 2016

    raw_dir = data_dir / "raw"
    proc_dir = data_dir / "processed"
    proc_dir.mkdir(parents=True, exist_ok=True)

    download_file(PEOPLE_REGISTER_URL, raw_dir / "people.csv", refresh=refresh)

    all_rows: list[dict[str, Any]] = []
    merged_players: dict[str, dict[str, Any]] = {}

    for comp, url in CRICSHEET_SOURCES[fmt].items():
        zip_path = download_file(url, raw_dir / f"{comp}_json.zip", refresh=refresh)
        rows, pstats = parse_zip(zip_path, fmt=fmt, competition=comp, min_year=min_year)
        all_rows.extend(rows)
        for pid, st in pstats.items():
            if pid not in merged_players:
                merged_players[pid] = dict(st)
            else:
                for k in (
                    "open_innings",
                    "total_bat_innings",
                    "stumpings",
                    "catches",
                    "balls_bowled",
                    "pp_balls_bowled",
                    "mid_balls_bowled",
                    "bowl_matches",
                    "intl_matches",
                    "ipl_matches",
                ):
                    merged_players[pid][k] += st[k]
                if st.get("latest_ipl_year", 0) > merged_players[pid].get("latest_ipl_year", 0):
                    merged_players[pid]["latest_ipl_year"] = st["latest_ipl_year"]
                if st.get("country"):
                    merged_players[pid]["country"] = st["country"]
                if st.get("ipl_team"):
                    merged_players[pid]["ipl_team"] = st["ipl_team"]

    balls_df = pd.DataFrame(all_rows)
    players_df = pd.DataFrame(list(merged_players.values()))

    prefix = fmt.lower()
    balls_out = proc_dir / f"{prefix}_balls.parquet"
    players_out = proc_dir / f"{prefix}_players_raw.parquet"
    balls_df.to_parquet(balls_out, index=False)
    players_df.to_parquet(players_out, index=False)
    print(f"[{fmt}] Saved {len(balls_df):,} balls and {len(players_df):,} players.")
    return balls_out, players_out


def ingest_t20(
    data_dir: Path = DEFAULT_DATA_DIR,
    min_year: int = 2021,
    refresh: bool = False,
) -> tuple[Path, Path]:
    return ingest_format("T20", data_dir=data_dir, min_year=min_year, refresh=refresh)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", default="T20", choices=["T20", "ODI", "TEST"])
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    ingest_format(args.format, refresh=args.refresh)
