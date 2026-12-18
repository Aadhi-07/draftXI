"""Build accurate 2026-updated player profiles and separated IPL/T20I/T20 stats from Cricsheet.

Outputs:
  - backend/data/player_profiles.json  (structured local player DB used by backend & pipeline)
  - data_pipeline/metadata.csv         (clean metadata for Cricsheet pipeline)
  - data_pipeline/role_overrides.csv   (explicit role locks for key players)
  - backend/data/featured_players.csv  (marquee & iconic IPL/T20 players)
"""

from __future__ import annotations

import csv
import json
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
RAW_DIR = ROOT_DIR / "data_pipeline" / "data" / "raw"
METADATA_CSV = ROOT_DIR / "data_pipeline" / "metadata.csv"
ROLE_OVERRIDES_CSV = ROOT_DIR / "data_pipeline" / "role_overrides.csv"
BACKEND_DATA_DIR = ROOT_DIR / "backend" / "data"
PROFILES_JSON = BACKEND_DATA_DIR / "player_profiles.json"
FEATURED_CSV = BACKEND_DATA_DIR / "featured_players.csv"

BOWLER_WICKET_KINDS = {
    "caught",
    "bowled",
    "lbw",
    "stumped",
    "caught and bowled",
    "hit wicket",
}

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

# Curated real-world cricket profiles keyed by Cricsheet ID.
# Format: (full_name, country, primary_role, batting_hand, bowling_style, bowling_type, player_category)
CURATED_PROFILES: dict[str, tuple[str, str, str, str, str, str, str]] = {
    # Indian Batters & Keepers
    "ba607b88": ("Virat Kohli", "India", "opener", "Right-hand bat", "Right-arm medium", "none", "Marquee"),
    "740742ef": ("Rohit Sharma", "India", "opener", "Right-hand bat", "Right-arm offbreak", "none", "Marquee"),
    "0a476045": ("Shikhar Dhawan", "India", "opener", "Left-hand bat", "Right-arm offbreak", "none", "IPL Legend"),
    "b4b99816": ("Shubman Gill", "India", "opener", "Right-hand bat", "Right-arm offbreak", "none", "Marquee"),
    "6c19c6e5": ("Yashasvi Jaiswal", "India", "opener", "Left-hand bat", "Right-arm legbreak", "none", "Marquee"),
    "f29185a1": ("Abhishek Sharma", "India", "opener", "Left-hand bat", "Slow left-arm orthodox", "spin", "Capped Indian"),
    "45a7f86c": ("Ruturaj Gaikwad", "India", "opener", "Right-hand bat", "Right-arm offbreak", "none", "Capped Indian"),
    "b17e2f24": ("KL Rahul", "India", "wk", "Right-hand bat", "None", "none", "Marquee"),
    "29e95537": ("Ajinkya Rahane", "India", "opener", "Right-hand bat", "Right-arm medium", "none", "Capped Indian"),
    "00ea847a": ("Mayank Agarwal", "India", "opener", "Right-hand bat", "None", "none", "Capped Indian"),
    "8ba8195d": ("Virender Sehwag", "India", "opener", "Right-hand bat", "Right-arm offbreak", "none", "IPL Legend"),
    "bb345e0b": ("Gautam Gambhir", "India", "opener", "Left-hand bat", "Right-arm legbreak", "none", "IPL Legend"),
    "b5797845": ("Priyansh Arya", "India", "opener", "Left-hand bat", "None", "none", "Uncapped"),
    "470f446b": ("Vaibhav Suryavanshi", "India", "opener", "Left-hand bat", "None", "none", "Uncapped"),
    "271f83cd": ("Suryakumar Yadav", "India", "middle_order", "Right-hand bat", "Right-arm offbreak", "none", "Marquee"),
    "85ec8e33": ("Shreyas Iyer", "India", "middle_order", "Right-hand bat", "Right-arm legbreak", "none", "Marquee"),
    "1dc12ab9": ("Suresh Raina", "India", "middle_order", "Left-hand bat", "Right-arm offbreak", "none", "IPL Legend"),
    "70d205c9": ("Ambati Rayudu", "India", "middle_order", "Right-hand bat", "Right-arm offbreak", "none", "IPL Legend"),
    "93b4fc78": ("Manish Pandey", "India", "middle_order", "Right-hand bat", "Right-arm medium", "none", "Capped Indian"),
    "fb2d1dda": ("Nitish Rana", "India", "middle_order", "Left-hand bat", "Right-arm offbreak", "none", "Capped Indian"),
    "a4e37e47": ("Shivam Dube", "India", "all_rounder", "Left-hand bat", "Right-arm medium", "pace", "Capped Indian"),
    "0c7f11b2": ("Tilak Varma", "India", "middle_order", "Left-hand bat", "Right-arm offbreak", "none", "Capped Indian"),
    "0a509d6b": ("Rinku Singh", "India", "middle_order", "Left-hand bat", "Right-arm offbreak", "none", "Capped Indian"),
    "1c914163": ("Yuvraj Singh", "India", "all_rounder", "Left-hand bat", "Slow left-arm orthodox", "spin", "IPL Legend"),
    "4a8a2e3b": ("MS Dhoni", "India", "wk", "Right-hand bat", "Right-arm medium", "none", "Marquee"),
    "919a3be2": ("Rishabh Pant", "India", "wk", "Left-hand bat", "None", "none", "Marquee"),
    "a4cc73aa": ("Sanju Samson", "India", "wk", "Right-hand bat", "None", "none", "Marquee"),
    "752f7486": ("Ishan Kishan", "India", "wk", "Left-hand bat", "None", "none", "Capped Indian"),
    "c03f1114": ("Dinesh Karthik", "India", "wk", "Right-hand bat", "None", "none", "IPL Legend"),
    "1c17e270": ("Robin Uthappa", "India", "wk", "Right-hand bat", "Right-arm medium", "none", "IPL Legend"),
    "fe11caa6": ("Wriddhiman Saha", "India", "wk", "Right-hand bat", "None", "none", "Capped Indian"),
    "b5da6c24": ("Parthiv Patel", "India", "wk", "Left-hand bat", "None", "none", "IPL Legend"),
    "890946a0": ("Naman Ojha", "India", "wk", "Right-hand bat", "None", "none", "Capped Indian"),

    # Indian All-Rounders & Bowlers
    "dbe50b21": ("Hardik Pandya", "India", "all_rounder", "Right-hand bat", "Right-arm medium-fast", "pace", "Marquee"),
    "fe93fd9d": ("Ravindra Jadeja", "India", "all_rounder", "Left-hand bat", "Slow left-arm orthodox", "spin", "Marquee"),
    "2e171977": ("Axar Patel", "India", "all_rounder", "Left-hand bat", "Slow left-arm orthodox", "spin", "Marquee"),
    "5b8c830e": ("Krunal Pandya", "India", "all_rounder", "Left-hand bat", "Slow left-arm orthodox", "spin", "Capped Indian"),
    "f19ccfad": ("Washington Sundar", "India", "all_rounder", "Left-hand bat", "Right-arm offbreak", "spin", "Capped Indian"),
    "39a2dfa8": ("Rahul Tewatia", "India", "all_rounder", "Left-hand bat", "Right-arm legbreak", "spin", "Uncapped"),
    "3c6ffae8": ("Yusuf Pathan", "India", "all_rounder", "Right-hand bat", "Right-arm offbreak", "spin", "IPL Legend"),
    "5fa06777": ("Irfan Pathan", "India", "all_rounder", "Left-hand bat", "Left-arm medium-fast", "pace", "IPL Legend"),
    "462411b3": ("Jasprit Bumrah", "India", "pace", "Right-hand bat", "Right-arm fast", "pace", "Marquee"),
    "244048f6": ("Arshdeep Singh", "India", "pace", "Left-hand bat", "Left-arm medium-fast", "pace", "Marquee"),
    "8cf9814c": ("Mohammed Shami", "India", "pace", "Right-hand bat", "Right-arm fast", "pace", "Marquee"),
    "2f49c897": ("Mohammed Siraj", "India", "pace", "Right-hand bat", "Right-arm fast", "pace", "Capped Indian"),
    "2e81a32d": ("Bhuvneshwar Kumar", "India", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Marquee"),
    "f986ca1a": ("Harshal Patel", "India", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Indian"),
    "ce820073": ("Sandeep Sharma", "India", "pace", "Right-hand bat", "Right-arm medium", "pace", "Capped Indian"),
    "1abb78f8": ("Shardul Thakur", "India", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Indian"),
    "23eeb873": ("Deepak Chahar", "India", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Indian"),
    "cc1e8c68": ("Umesh Yadav", "India", "pace", "Right-hand bat", "Right-arm fast", "pace", "Capped Indian"),
    "1e66c162": ("Jaydev Unadkat", "India", "pace", "Right-hand bat", "Left-arm medium-fast", "pace", "Capped Indian"),
    "759ac88f": ("Mohit Sharma", "India", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Indian"),
    "5bb1a1c4": ("Ishant Sharma", "India", "pace", "Right-hand bat", "Right-arm fast-medium", "pace", "Capped Indian"),
    "91a4a398": ("Zaheer Khan", "India", "pace", "Right-hand bat", "Left-arm fast-medium", "pace", "IPL Legend"),
    "96fd40ae": ("Ashish Nehra", "India", "pace", "Right-hand bat", "Left-arm medium-fast", "pace", "IPL Legend"),
    "c33d8116": ("Mohsin Khan", "India", "pace", "Left-hand bat", "Left-arm medium-fast", "pace", "Uncapped"),
    "57ee1fde": ("Yuzvendra Chahal", "India", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "Marquee"),
    "8d2c70ad": ("Kuldeep Yadav", "India", "spin", "Left-hand bat", "Left-arm wrist-spin", "spin", "Marquee"),
    "5b7ab5a9": ("Varun Chakaravarthy", "India", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "Marquee"),
    "df064e1a": ("Ravi Bishnoi", "India", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "Capped Indian"),
    "495d42a5": ("Ravichandran Ashwin", "India", "spin", "Right-hand bat", "Right-arm offbreak", "spin", "Marquee"),
    "98ae73b1": ("Piyush Chawla", "India", "spin", "Left-hand bat", "Right-arm legbreak", "spin", "IPL Legend"),
    "6b19d823": ("Amit Mishra", "India", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "IPL Legend"),
    "8b5b6769": ("Harbhajan Singh", "India", "spin", "Right-hand bat", "Right-arm offbreak", "spin", "IPL Legend"),

    # Overseas Stars
    "db584dad": ("Chris Gayle", "West Indies", "opener", "Left-hand bat", "Right-arm offbreak", "none", "IPL Legend"),
    "dcce6f09": ("David Warner", "Australia", "opener", "Left-hand bat", "Right-arm legbreak", "none", "IPL Legend"),
    "3355b542": ("Faf du Plessis", "South Africa", "opener", "Right-hand bat", "Right-arm legbreak", "none", "Capped Overseas"),
    "99b75528": ("Jos Buttler", "England", "wk", "Right-hand bat", "None", "none", "Marquee"),
    "372455c4": ("Quinton de Kock", "South Africa", "wk", "Left-hand bat", "None", "none", "Capped Overseas"),
    "3d284ca3": ("Phil Salt", "England", "wk", "Right-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "235c2bb6": ("Heinrich Klaasen", "South Africa", "wk", "Right-hand bat", "Right-arm offbreak", "none", "Marquee"),
    "3241e3fd": ("Nicholas Pooran", "West Indies", "wk", "Left-hand bat", "Right-arm offbreak", "none", "Marquee"),
    "c4487b84": ("AB de Villiers", "South Africa", "wk", "Right-hand bat", "Right-arm medium", "none", "IPL Legend"),
    "abb83e27": ("Jonny Bairstow", "England", "wk", "Right-hand bat", "None", "none", "Capped Overseas"),
    "bf74b130": ("Finn Allen", "New Zealand", "opener", "Right-hand bat", "None", "none", "Capped Overseas"),
    "2be41edb": ("Martin Guptill", "New Zealand", "opener", "Right-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "af2c687b": ("Colin Munro", "New Zealand", "opener", "Left-hand bat", "Right-arm medium-fast", "none", "Capped Overseas"),
    "b8a55852": ("Brendon McCullum", "New Zealand", "opener", "Right-hand bat", "Right-arm medium", "none", "IPL Legend"),
    "b8d490fd": ("Aaron Finch", "Australia", "opener", "Right-hand bat", "Slow left-arm orthodox", "none", "Capped Overseas"),
    "d67d5f00": ("David Miller", "South Africa", "middle_order", "Left-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "48a1d7b7": ("Shimron Hetmyer", "West Indies", "middle_order", "Left-hand bat", "None", "none", "Capped Overseas"),
    "4ae1755b": ("Harry Brook", "England", "middle_order", "Right-hand bat", "Right-arm medium", "none", "Capped Overseas"),
    "f1f99156": ("Tim David", "Australia", "middle_order", "Right-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "844e79d1": ("Dewald Brevis", "South Africa", "middle_order", "Right-hand bat", "Right-arm legbreak", "none", "Capped Overseas"),
    "30a45b23": ("Steve Smith", "Australia", "middle_order", "Right-hand bat", "Right-arm legbreak", "none", "Capped Overseas"),
    "d027ba9f": ("Kane Williamson", "New Zealand", "middle_order", "Right-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "d2a6c0e6": ("Eoin Morgan", "England", "middle_order", "Left-hand bat", "Right-arm medium", "none", "IPL Legend"),
    "b61a3e1a": ("Ross Taylor", "New Zealand", "middle_order", "Right-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "2e8994e7": ("JP Duminy", "South Africa", "middle_order", "Left-hand bat", "Right-arm offbreak", "none", "IPL Legend"),
    "6a26221c": ("Aiden Markram", "South Africa", "middle_order", "Right-hand bat", "Right-arm offbreak", "none", "Capped Overseas"),
    "9d430b40": ("Sunil Narine", "West Indies", "all_rounder", "Left-hand bat", "Right-arm offbreak", "spin", "Marquee"),
    "bbd41817": ("Andre Russell", "West Indies", "all_rounder", "Right-hand bat", "Right-arm fast", "pace", "Marquee"),
    "a757b0d8": ("Kieron Pollard", "West Indies", "all_rounder", "Right-hand bat", "Right-arm medium", "pace", "IPL Legend"),
    "87e562a9": ("Dwayne Bravo", "West Indies", "all_rounder", "Right-hand bat", "Right-arm medium-fast", "pace", "IPL Legend"),
    "4329fbb5": ("Shane Watson", "Australia", "all_rounder", "Right-hand bat", "Right-arm fast-medium", "pace", "IPL Legend"),
    "b681e71e": ("Glenn Maxwell", "Australia", "all_rounder", "Right-hand bat", "Right-arm offbreak", "spin", "Marquee"),
    "d9273ee7": ("Marcus Stoinis", "Australia", "all_rounder", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Overseas"),
    "3d8feaf8": ("Mitchell Marsh", "Australia", "all_rounder", "Right-hand bat", "Right-arm fast-medium", "pace", "Capped Overseas"),
    "7dc35884": ("Shakib Al Hasan", "Bangladesh", "all_rounder", "Left-hand bat", "Slow left-arm orthodox", "spin", "Capped Overseas"),
    "bb351c23": ("Moeen Ali", "England", "all_rounder", "Left-hand bat", "Right-arm offbreak", "spin", "Capped Overseas"),
    "86dc8f2e": ("Jacques Kallis", "South Africa", "all_rounder", "Right-hand bat", "Right-arm fast-medium", "pace", "IPL Legend"),
    "73c18486": ("Kyle Mayers", "West Indies", "all_rounder", "Left-hand bat", "Right-arm medium", "pace", "Capped Overseas"),
    "c3d35165": ("Albie Morkel", "South Africa", "all_rounder", "Left-hand bat", "Right-arm medium-fast", "pace", "IPL Legend"),
    "5f547c8b": ("Rashid Khan", "Afghanistan", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "Marquee"),
    "acee4cc4": ("Imran Tahir", "South Africa", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "IPL Legend"),
    "a818c1be": ("Trent Boult", "New Zealand", "pace", "Right-hand bat", "Left-arm fast-medium", "pace", "Marquee"),
    "e62dd25d": ("Kagiso Rabada", "South Africa", "pace", "Left-hand bat", "Right-arm fast", "pace", "Marquee"),
    "ded9240e": ("Pat Cummins", "Australia", "pace", "Right-hand bat", "Right-arm fast", "pace", "Marquee"),
    "a12e1d51": ("Lasith Malinga", "Sri Lanka", "pace", "Right-hand bat", "Right-arm fast", "pace", "IPL Legend"),
    "0a8fce53": ("Mustafizur Rahman", "Bangladesh", "pace", "Left-hand bat", "Left-arm fast-medium", "pace", "Capped Overseas"),
    "8fd1a8f5": ("Dale Steyn", "South Africa", "pace", "Right-hand bat", "Right-arm fast", "pace", "IPL Legend"),
    "13c35c9e": ("Tim Southee", "New Zealand", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Overseas"),
    "64839cb3": ("Matheesha Pathirana", "Sri Lanka", "pace", "Right-hand bat", "Right-arm fast", "pace", "Capped Overseas"),
    "5318ee68": ("Nahid Rana", "Bangladesh", "pace", "Right-hand bat", "Right-arm fast", "pace", "Capped Overseas"),
    "3f5f39cd": ("Al-Amin Hossain", "Bangladesh", "pace", "Right-hand bat", "Right-arm medium-fast", "pace", "Capped Overseas"),
    "f0e722e0": ("Usman Shinwari", "Pakistan", "pace", "Right-hand bat", "Left-arm fast", "pace", "Capped Overseas"),
    "abb7c76c": ("Abrar Ahmed", "Pakistan", "spin", "Right-hand bat", "Right-arm legbreak", "spin", "Capped Overseas"),
    "69d03465": ("Alex Carey", "Australia", "wk", "Left-hand bat", "None", "none", "Capped Overseas"),
}

PRIMARY_ROLE_TO_AUCTION_SET = {
    "opener": "OPENER",
    "middle_order": "MIDDLE_ORDER",
    "wk": "WICKETKEEPER",
    "all_rounder": "ALL_ROUNDER",
    "pace": "PACE",
    "spin": "SPIN",
}


def _empty_comp_stats() -> dict[str, Any]:
    return {
        "matches": 0,
        "innings": 0,
        "runs": 0,
        "balls": 0,
        "outs": 0,
        "hundreds": 0,
        "fifties": 0,
        "highest_score": 0,
        "fours": 0,
        "sixes": 0,
        "wickets": 0,
        "bowl_balls": 0,
        "bowl_runs": 0,
        "open_innings": 0,
        "stumpings": 0,
        "catches": 0,
        "first_season": None,
        "last_season": None,
    }


def _finalize_comp_stats(raw: dict[str, Any]) -> dict[str, Any]:
    runs = int(raw["runs"])
    balls = int(raw["balls"])
    outs = int(raw["outs"])
    wkts = int(raw["wickets"])
    b_balls = int(raw["bowl_balls"])
    b_runs = int(raw["bowl_runs"])
    return {
        "matches": int(raw["matches"]),
        "innings": int(raw["innings"]),
        "runs": runs,
        "balls": balls,
        "average": round(runs / outs, 2) if outs > 0 else round(float(runs), 2),
        "strike_rate": round((runs * 100.0) / balls, 2) if balls > 0 else 0.0,
        "hundreds": int(raw["hundreds"]),
        "fifties": int(raw["fifties"]),
        "highest_score": int(raw["highest_score"]),
        "fours": int(raw["fours"]),
        "sixes": int(raw["sixes"]),
        "wickets": wkts,
        "bowl_balls": b_balls,
        "bowl_runs": b_runs,
        "economy": round((b_runs * 6.0) / b_balls, 2) if b_balls > 0 else 0.0,
        "bowling_avg": round(b_runs / wkts, 2) if wkts > 0 else 0.0,
        "bowling_sr": round(b_balls / wkts, 2) if wkts > 0 else 0.0,
        "first_season": raw["first_season"],
        "last_season": raw["last_season"],
    }


def _merge_comp_stats(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = _empty_comp_stats()
    for k in (
        "matches",
        "innings",
        "runs",
        "balls",
        "outs",
        "hundreds",
        "fifties",
        "fours",
        "sixes",
        "wickets",
        "bowl_balls",
        "bowl_runs",
        "open_innings",
        "stumpings",
        "catches",
    ):
        out[k] = int(a[k]) + int(b[k])
    out["highest_score"] = max(int(a["highest_score"]), int(b["highest_score"]))
    fs = [x for x in (a["first_season"], b["first_season"]) if x is not None]
    ls = [x for x in (a["last_season"], b["last_season"]) if x is not None]
    out["first_season"] = min(fs) if fs else None
    out["last_season"] = max(ls) if ls else None
    return out


def build_profiles() -> dict[str, dict[str, Any]]:
    people: dict[str, dict[str, str]] = {}
    people_path = RAW_DIR / "people.csv"
    if people_path.exists():
        with open(people_path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                people[r["identifier"]] = r

    comp_stats: dict[str, dict[str, dict[str, Any]]] = {
        "ipl": defaultdict(_empty_comp_stats),
        "t20i": defaultdict(_empty_comp_stats),
    }
    raw_names: dict[str, str] = {}
    inferred_country: dict[str, str] = {}
    bowl_mid_balls: dict[str, int] = defaultdict(int)
    bowl_total_balls: dict[str, int] = defaultdict(int)

    for comp, zp in (("ipl", RAW_DIR / "ipl_json.zip"), ("t20i", RAW_DIR / "t20i_json.zip")):
        if not zp.exists():
            continue
        with zipfile.ZipFile(zp, "r") as zf:
            for name in zf.namelist():
                if not name.endswith(".json"):
                    continue
                match = json.loads(zf.read(name))
                info = match.get("info", {})
                if info.get("gender") != "male":
                    continue
                dates = info.get("dates", [])
                if not dates:
                    continue
                year = int(str(dates[0])[:4])
                reg = info.get("registry", {}).get("people", {})
                for tname, plist in (info.get("players") or {}).items():
                    for pname in plist:
                        pid = reg.get(pname, pname)
                        raw_names[pid] = pname
                        if comp == "t20i" and tname in FULL_MEMBER_TEAMS:
                            inferred_country[pid] = tname
                        st = comp_stats[comp][pid]
                        st["matches"] += 1
                        st["first_season"] = year if st["first_season"] is None else min(st["first_season"], year)
                        st["last_season"] = year if st["last_season"] is None else max(st["last_season"], year)

                for inn in match.get("innings", []):
                    batted: dict[str, int] = defaultdict(int)
                    opened: set[str] = set()
                    for ov in inn.get("overs", []):
                        onum = int(ov["over"])
                        for d in ov.get("deliveries", []):
                            bid = reg.get(d["batter"], d["batter"])
                            nsid = reg.get(d["non_striker"], d["non_striker"])
                            bwid = reg.get(d["bowler"], d["bowler"])
                            ex = d.get("extras", {})
                            legal = "wides" not in ex and "noballs" not in ex
                            rb = int(d.get("runs", {}).get("batter", 0))
                            batted[bid] += rb
                            if onum == 0:
                                opened.add(bid)
                                opened.add(nsid)
                            sb = comp_stats[comp][bid]
                            sb["runs"] += rb
                            if rb == 4:
                                sb["fours"] += 1
                            elif rb == 6:
                                sb["sixes"] += 1
                            if "wides" not in ex:
                                sb["balls"] += 1

                            sbw = comp_stats[comp][bwid]
                            if legal:
                                sbw["bowl_balls"] += 1
                                bowl_total_balls[bwid] += 1
                                if 6 <= onum < 15:
                                    bowl_mid_balls[bwid] += 1
                            sbw["bowl_runs"] += int(d.get("runs", {}).get("total", 0)) - int(ex.get("byes", 0)) - int(ex.get("legbyes", 0))

                            for w in d.get("wickets", []):
                                pout = reg.get(w.get("player_out", ""), w.get("player_out", ""))
                                if pout:
                                    comp_stats[comp][pout]["outs"] += 1
                                wk = w.get("kind")
                                if wk in BOWLER_WICKET_KINDS:
                                    sbw["wickets"] += 1
                                for fl in w.get("fielders", []):
                                    fn = fl.get("name")
                                    if fn:
                                        fid = reg.get(fn, fn)
                                        if wk == "stumped":
                                            comp_stats[comp][fid]["stumpings"] += 1
                                        elif wk == "caught":
                                            comp_stats[comp][fid]["catches"] += 1

                    for bid, iruns in batted.items():
                        sb = comp_stats[comp][bid]
                        sb["innings"] += 1
                        if iruns > sb["highest_score"]:
                            sb["highest_score"] = iruns
                        if iruns >= 100:
                            sb["hundreds"] += 1
                        elif iruns >= 50:
                            sb["fifties"] += 1
                    for oid in opened:
                        comp_stats[comp][oid]["open_innings"] += 1

    # Load any existing image_url mappings so we preserve fetched photos across rebuilds
    existing_images: dict[str, str] = {}
    if PROFILES_JSON.exists():
        try:
            old_data = json.loads(PROFILES_JSON.read_text(encoding="utf-8"))
            for pid, pinfo in old_data.items():
                if isinstance(pinfo, dict) and pinfo.get("image_url"):
                    existing_images[pid] = pinfo["image_url"]
        except Exception:
            pass

    all_pids = set(comp_stats["ipl"].keys()) | set(comp_stats["t20i"].keys())
    profiles: dict[str, dict[str, Any]] = {}

    for pid in sorted(all_pids):
        ipl_raw = comp_stats["ipl"].get(pid, _empty_comp_stats())
        t20i_raw = comp_stats["t20i"].get(pid, _empty_comp_stats())
        tot_raw = _merge_comp_stats(ipl_raw, t20i_raw)

        # Keep players with meaningful T20/IPL presence or curated
        if pid not in CURATED_PROFILES and tot_raw["matches"] < 10 and tot_raw["innings"] < 8 and tot_raw["bowl_balls"] < 120:
            continue

        if pid in CURATED_PROFILES:
            full_name, country, primary_role, batting_hand, bowling_style, bowling_type, category = CURATED_PROFILES[pid]
            meta_src = "curated_2026"
        else:
            p_reg = people.get(pid, {})
            full_name = (p_reg.get("unique_name") or p_reg.get("name") or raw_names.get(pid) or pid).strip()
            country = inferred_country.get(pid)
            b_tot = bowl_total_balls.get(pid, 0)
            inferred_btype = (
                "spin"
                if b_tot >= 60 and (bowl_mid_balls.get(pid, 0) / max(1, b_tot)) > 0.62
                else ("pace" if b_tot >= 60 else "none")
            )
            if tot_raw["stumpings"] >= 2:
                primary_role = "wk"
            elif tot_raw["runs"] >= 800 and tot_raw["wickets"] >= 40 and tot_raw["bowl_balls"] >= 400:
                primary_role = "all_rounder"
            elif tot_raw["wickets"] >= 25 or tot_raw["bowl_balls"] >= 300:
                primary_role = inferred_btype if inferred_btype != "none" else "pace"
            elif tot_raw["innings"] >= 5 and (tot_raw["open_innings"] / max(1, tot_raw["innings"])) >= 0.50:
                primary_role = "opener"
            else:
                primary_role = "middle_order"

            batting_hand = None
            bowling_style = "Right-arm fast-medium" if inferred_btype == "pace" else ("Right-arm spin" if inferred_btype == "spin" else "None")
            bowling_type = inferred_btype
            if country == "India":
                category = "Capped Indian" if t20i_raw["matches"] > 0 else "Uncapped"
            elif country:
                category = "Capped Overseas"
            else:
                category = "Uncapped"
            meta_src = "cricsheet_2026"

        profiles[pid] = {
            "cricsheet_id": pid,
            "full_name": full_name,
            "country": country,
            "primary_role": primary_role,
            "auction_role": PRIMARY_ROLE_TO_AUCTION_SET[primary_role],
            "batting_hand": batting_hand,
            "bowling_style": bowling_style,
            "bowling_type": bowling_type,
            "player_category": category,
            "image_url": existing_images.get(pid),
            "metadata_source": meta_src,
            "stats_season_label": "IPL 2008-2026 | T20I 2005-2026",
            "stats": {
                "ipl": _finalize_comp_stats(ipl_raw),
                "t20i": _finalize_comp_stats(t20i_raw),
                "t20_overall": _finalize_comp_stats(tot_raw),
            },
        }

    return profiles


def write_outputs(profiles: dict[str, dict[str, Any]]) -> None:
    BACKEND_DATA_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_JSON.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding="utf-8")

    # Sort by IPL + T20I matches desc for clean CSVs
    ordered = sorted(
        profiles.values(),
        key=lambda p: (
            p["stats"]["ipl"]["matches"] * 2 + p["stats"]["t20i"]["matches"]
        ),
        reverse=True,
    )

    with open(METADATA_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cricsheet_id", "name", "batting_hand", "bowling_style", "bowling_type", "primary_role"])
        for p in ordered:
            w.writerow([
                p["cricsheet_id"],
                p["full_name"],
                p["batting_hand"] or "",
                p["bowling_style"] or "",
                p["bowling_type"],
                p["primary_role"],
            ])

    with open(ROLE_OVERRIDES_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cricsheet_id", "auction_role", "notes"])
        for pid, tup in CURATED_PROFILES.items():
            w.writerow([pid, PRIMARY_ROLE_TO_AUCTION_SET[tup[2]], f"{tup[0]} ({tup[6]})"])

    with open(FEATURED_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["player_id", "full_name", "note"])
        for pid, tup in CURATED_PROFILES.items():
            w.writerow([pid, tup[0], f"{tup[1]} - {tup[6]}"])

    print(f"Wrote {len(profiles)} player profiles to {PROFILES_JSON}")
    print(f"Updated {METADATA_CSV}, {ROLE_OVERRIDES_CSV}, {FEATURED_CSV}")


if __name__ == "__main__":
    profs = build_profiles()
    write_outputs(profs)
