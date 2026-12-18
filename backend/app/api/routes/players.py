from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.player_profiles import enrich_player_payload
from app.models.league import MatchFormat
from app.models.player import Player, PlayerExternalId, PlayerRating, RatingSnapshot
from app.models.user import User

router = APIRouter(prefix="/api/players", tags=["players"])

SORTABLE_ATTRS = {
    "primary_overall",
    "bat_power",
    "bat_tempo",
    "bat_consistency",
    "bat_anchor",
    "bat_vs_pace",
    "bat_vs_spin",
    "bat_clutch",
    "bowl_wicket_taking",
    "bowl_control",
    "bowl_powerplay",
    "bowl_death",
    "bowl_stamina",
    "fielding",
    "keeping",
    "form",
}


class PlayerRatingOut(BaseModel):
    player_id: str
    name: str
    country: str | None = None
    primary_role: str
    bowling_type: str
    batting_hand: str | None
    bowling_style: str | None = None
    image_url: str | None = None
    player_category: str | None = None
    primary_overall: int
    bat_power: int
    bat_tempo: int
    bat_consistency: int
    bat_anchor: int
    bat_vs_pace: int
    bat_vs_spin: int
    bat_clutch: int
    bowl_wicket_taking: int
    bowl_control: int
    bowl_powerplay: int
    bowl_death: int
    bowl_stamina: int
    fielding: int
    keeping: int
    form: int
    is_rookie: bool
    raw_stats: dict[str, Any] | None
    sample_balls_bat: int
    sample_balls_bowl: int


@router.get("/formats")
async def list_available_formats(
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, list[str]]:
    rows = (await db.scalars(select(RatingSnapshot.format).distinct())).all()
    order = {"T20": 0, "ODI": 1, "TEST": 2}
    available = sorted({r.value for r in rows}, key=lambda f: order.get(f, 99))
    return {"available_formats": available}


@router.get("", response_model=list[PlayerRatingOut])
async def list_players(
    format: MatchFormat = MatchFormat.T20,
    role: str | None = Query(default=None),
    q: str | None = Query(default=None),
    sort_by: str = Query(default="primary_overall"),
    limit: int = Query(default=600, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> list[PlayerRatingOut]:
    if sort_by not in SORTABLE_ATTRS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid sort_by attribute: {sort_by}",
        )

    snapshot = await db.scalar(
        select(RatingSnapshot)
        .where(RatingSnapshot.format == format)
        .order_by(desc(RatingSnapshot.created_at))
        .limit(1)
    )
    if snapshot is None:
        return []

    sort_col = getattr(PlayerRating, sort_by)
    stmt = (
        select(Player, PlayerRating)
        .join(PlayerRating, PlayerRating.player_id == Player.id)
        .where(PlayerRating.snapshot_id == snapshot.id)
        .order_by(desc(sort_col), desc(PlayerRating.primary_overall))
        .limit(limit)
    )
    if role:
        stmt = stmt.where(Player.primary_role == role)
    if q:
        stmt = stmt.where(Player.name.ilike(f"%{q.strip()}%"))

    rows = (await db.execute(stmt)).all()
    pids = [p.id for p, _ in rows]
    ext_map: dict[Any, str] = {}
    if pids:
        ext_rows = (
            await db.execute(
                select(PlayerExternalId.player_id, PlayerExternalId.external_id).where(
                    PlayerExternalId.player_id.in_(pids),
                    PlayerExternalId.source == "cricsheet",
                )
            )
        ).all()
        ext_map = {pid: eid for pid, eid in ext_rows}

    out: list[PlayerRatingOut] = []
    for p, r in rows:
        enr = enrich_player_payload(
            cricsheet_id=ext_map.get(p.id),
            name=p.name,
            country=p.country,
            primary_role=p.primary_role,
            batting_hand=p.batting_hand,
            bowling_style=p.bowling_style,
            bowling_type=r.bowling_type,
            image_url=p.image_url,
            player_category=p.player_category,
            raw_stats=r.raw_stats,
        )
        out.append(
            PlayerRatingOut(
                player_id=str(p.id),
                name=enr["name"],
                country=enr["country"],
                primary_role=enr["primary_role"],
                bowling_type=enr["bowling_type"],
                batting_hand=enr["batting_hand"],
                bowling_style=enr["bowling_style"],
                image_url=enr["image_url"],
                player_category=enr["player_category"],
                primary_overall=r.primary_overall,
                bat_power=r.bat_power,
                bat_tempo=r.bat_tempo,
                bat_consistency=r.bat_consistency,
                bat_anchor=r.bat_anchor,
                bat_vs_pace=r.bat_vs_pace,
                bat_vs_spin=r.bat_vs_spin,
                bat_clutch=r.bat_clutch,
                bowl_wicket_taking=r.bowl_wicket_taking,
                bowl_control=r.bowl_control,
                bowl_powerplay=r.bowl_powerplay,
                bowl_death=r.bowl_death,
                bowl_stamina=r.bowl_stamina,
                fielding=r.fielding,
                keeping=r.keeping,
                form=r.form,
                is_rookie=r.is_rookie,
                raw_stats=enr["raw_stats"],
                sample_balls_bat=r.sample_balls_bat,
                sample_balls_bowl=r.sample_balls_bowl,
            )
        )
    return out
