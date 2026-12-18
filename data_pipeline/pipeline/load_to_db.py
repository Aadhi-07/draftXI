import os
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, text

from pipeline.ingest_cricsheet import DEFAULT_DATA_DIR


def normalize_sync_database_url(url: str | None) -> str:
    if url is None or not url.strip():
        raise ValueError("DATABASE_URL is not set")
    cleaned = url.strip()
    for prefix in (
        "postgres://",
        "postgresql://",
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgresql+psycopg2://",
    ):
        if cleaned.startswith(prefix):
            return f"postgresql+psycopg://{cleaned[len(prefix):]}"
    return cleaned


def load_snapshot(
    fmt: str = "T20",
    data_dir: Path = DEFAULT_DATA_DIR,
    snapshot_label: str | None = None,
    db_url: str | None = None,
) -> None:
    resolved_url = normalize_sync_database_url(
        db_url or os.getenv("SYNC_DATABASE_URL") or os.getenv("DATABASE_URL")
    )
    fmt = fmt.upper()
    if snapshot_label is None:
        snapshot_label = f"{fmt}-latest"
    ratings_path = data_dir / "processed" / f"{fmt.lower()}_ratings.parquet"
    df = pd.read_parquet(ratings_path)

    engine = create_engine(resolved_url)
    with engine.begin() as conn:
        # 1. Fetch existing cricsheet external IDs -> player_id
        existing_ext = dict(
            conn.execute(
                text(
                    "SELECT external_id, player_id FROM player_external_ids WHERE source = 'cricsheet'"
                )
            ).fetchall()
        )

        # 2. Batch upsert players & external IDs
        player_id_map: dict[str, uuid.UUID] = {}
        new_players: list[dict[str, Any]] = []
        update_players: list[dict[str, Any]] = []
        new_ext_ids: list[dict[str, Any]] = []

        for _, row in df.iterrows():
            cs_id = str(row["cricsheet_id"])
            pid = existing_ext.get(cs_id)
            p_params = {
                "name": str(row["display_name"]),
                "country": str(row["country"]) if "country" in row and pd.notna(row["country"]) else None,
                "batting_hand": row["batting_hand"] if pd.notna(row["batting_hand"]) else None,
                "bowling_style": row["bowling_style"] if pd.notna(row["bowling_style"]) else None,
                "bowling_type": str(row["bowling_type"]),
                "primary_role": str(row["primary_role"]),
                "auction_role": str(row["auction_role"]) if "auction_role" in row and pd.notna(row["auction_role"]) else None,
                "image_url": str(row["image_url"]) if "image_url" in row and pd.notna(row["image_url"]) else None,
                "player_category": str(row["player_category"]) if "player_category" in row and pd.notna(row["player_category"]) else None,
                "metadata_source": str(row["metadata_source"]),
            }
            if pid is None:
                pid = uuid.uuid4()
                new_players.append({"id": pid, **p_params})
                new_ext_ids.append(
                    {"id": uuid.uuid4(), "player_id": pid, "source": "cricsheet", "ext_id": cs_id}
                )
                cricinfo_id = row.get("key_cricinfo")
                if pd.notna(cricinfo_id) and str(cricinfo_id).strip():
                    new_ext_ids.append(
                        {
                            "id": uuid.uuid4(),
                            "player_id": pid,
                            "source": "cricinfo",
                            "ext_id": str(cricinfo_id).strip(),
                        }
                    )
            else:
                update_players.append({"id": pid, **p_params})
            player_id_map[cs_id] = pid

        if new_players:
            conn.execute(
                text(
                    """
                    INSERT INTO players (id, name, country, batting_hand, bowling_style, bowling_type, primary_role, auction_role, image_url, player_category, metadata_source)
                    VALUES (:id, :name, :country, :batting_hand, :bowling_style, :bowling_type, :primary_role, :auction_role, :image_url, :player_category, :metadata_source)
                    """
                ),
                new_players,
            )
        if new_ext_ids:
            conn.execute(
                text(
                    """
                    INSERT INTO player_external_ids (id, player_id, source, external_id)
                    VALUES (:id, :player_id, :source, :ext_id)
                    ON CONFLICT (source, external_id) DO NOTHING
                    """
                ),
                new_ext_ids,
            )
        if update_players:
            conn.execute(
                text(
                    """
                    UPDATE players
                    SET name = :name,
                        country = COALESCE(:country, country),
                        batting_hand = :batting_hand,
                        bowling_style = :bowling_style,
                        bowling_type = :bowling_type,
                        primary_role = :primary_role,
                        auction_role = COALESCE(:auction_role, auction_role),
                        image_url = COALESCE(:image_url, image_url),
                        player_category = COALESCE(:player_category, player_category),
                        metadata_source = :metadata_source
                    WHERE id = :id
                    """
                ),
                update_players,
            )

        # 3. Create or replace snapshot
        conn.execute(
            text("DELETE FROM rating_snapshots WHERE label = :label AND format = :fmt"),
            {"label": snapshot_label, "fmt": fmt},
        )
        snapshot_id = uuid.uuid4()
        import json

        conn.execute(
            text(
                """
                INSERT INTO rating_snapshots (id, label, format, source_info)
                VALUES (:id, :label, :fmt, CAST(:source_info AS jsonb))
                """
            ),
            {
                "id": snapshot_id,
                "label": snapshot_label,
                "fmt": fmt,
                "source_info": json.dumps(
                    {"source": "cricsheet (ODC-By)", "player_count": len(df)}
                ),
            },
        )

        # 4. Bulk insert player_ratings
        rating_rows = []
        for _, row in df.iterrows():
            cs_id = str(row["cricsheet_id"])
            rating_rows.append(
                {
                    "id": uuid.uuid4(),
                    "snapshot_id": snapshot_id,
                    "player_id": player_id_map[cs_id],
                    "format": fmt,
                    "bat_power": int(row["bat_power"]),
                    "bat_tempo": int(row["bat_tempo"]),
                    "bat_consistency": int(row["bat_consistency"]),
                    "bat_anchor": int(row["bat_anchor"]),
                    "bat_vs_pace": int(row["bat_vs_pace"]),
                    "bat_vs_spin": int(row["bat_vs_spin"]),
                    "bat_clutch": int(row["bat_clutch"]),
                    "bowl_wicket_taking": int(row["bowl_wicket_taking"]),
                    "bowl_control": int(row["bowl_control"]),
                    "bowl_powerplay": int(row["bowl_powerplay"]),
                    "bowl_death": int(row["bowl_death"]),
                    "bowl_stamina": int(row["bowl_stamina"]),
                    "bowling_type": str(row["bowling_type"]),
                    "fielding": int(row["fielding"]),
                    "keeping": int(row["keeping"]),
                    "form": int(row["form"]),
                    "overall_by_role": json.dumps(dict(row["overall_by_role"])),
                    "raw_stats": json.dumps(dict(row["raw_stats"])) if row.get("raw_stats") else None,
                    "is_rookie": bool(row.get("is_rookie", False)),
                    "primary_overall": int(row["primary_overall"]),
                    "sample_balls_bat": int(row["bat_balls"]),
                    "sample_balls_bowl": int(row["bowl_balls"]),
                }
            )

        conn.execute(
            text(
                """
                INSERT INTO player_ratings (
                    id, snapshot_id, player_id, format,
                    bat_power, bat_tempo, bat_consistency, bat_anchor,
                    bat_vs_pace, bat_vs_spin, bat_clutch,
                    bowl_wicket_taking, bowl_control, bowl_powerplay, bowl_death, bowl_stamina,
                    bowling_type, fielding, keeping, form,
                    overall_by_role, raw_stats, is_rookie, primary_overall, sample_balls_bat, sample_balls_bowl
                ) VALUES (
                    :id, :snapshot_id, :player_id, :format,
                    :bat_power, :bat_tempo, :bat_consistency, :bat_anchor,
                    :bat_vs_pace, :bat_vs_spin, :bat_clutch,
                    :bowl_wicket_taking, :bowl_control, :bowl_powerplay, :bowl_death, :bowl_stamina,
                    :bowling_type, :fielding, :keeping, :form,
                    CAST(:overall_by_role AS jsonb), CAST(:raw_stats AS jsonb), :is_rookie, :primary_overall, :sample_balls_bat, :sample_balls_bowl
                )
                """
            ),
            rating_rows,
        )

    print(f"Loaded snapshot '{snapshot_label}' with {len(rating_rows):,} player ratings to DB.")


def load_t20_snapshot(
    data_dir: Path = DEFAULT_DATA_DIR,
    snapshot_label: str = "T20-latest",
    db_url: str | None = None,
) -> None:
    load_snapshot("T20", data_dir=data_dir, snapshot_label=snapshot_label, db_url=db_url)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--format", default="T20", choices=["T20", "ODI", "TEST"])
    args = parser.parse_args()
    load_snapshot(args.format)
