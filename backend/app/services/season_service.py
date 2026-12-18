import random
import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.draft.auction_roles import AUCTION_SET_ORDER, SET_TO_PRIMARY_ROLE, load_auction_pool_config
from app.models.draft import DraftPick, DraftSession, DraftStatus
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating
from app.models.season import (
    Fixture,
    FixtureStage,
    FixtureStatus,
    LeagueAuditLog,
    Lineup,
    MatchBallEvent,
    Season,
    SeasonStatus,
)
from app.models.user import User
from app.sim import (
    PitchType,
    SimPlayer,
    SimTeam,
    simulate_odi_match,
    simulate_t20_match,
    simulate_test_match,
)


def generate_round_robin_pairings(team_ids: list[uuid.UUID]) -> list[tuple[int, uuid.UUID, uuid.UUID]]:
    """Return list of (round_number, home_team_id, away_team_id) using the circle method."""
    teams: list[uuid.UUID | None] = list(team_ids)
    if len(teams) % 2 == 1:
        teams.append(None)  # bye

    n = len(teams)
    pairings: list[tuple[int, uuid.UUID, uuid.UUID]] = []
    for rnd in range(1, n):
        for i in range(n // 2):
            t1 = teams[i]
            t2 = teams[n - 1 - i]
            if t1 is not None and t2 is not None:
                if rnd % 2 == 0:
                    pairings.append((rnd, t2, t1))
                else:
                    pairings.append((rnd, t1, t2))
        teams = [teams[0]] + [teams[-1]] + teams[1:-1]
    return pairings


def compute_standings(
    teams: list[LeagueTeam], fixtures: list[Fixture], fmt: MatchFormat = MatchFormat.T20
) -> list[dict[str, Any]]:
    """Compute league standings (Points, NRR) from completed LEAGUE fixtures."""
    stats: dict[str, dict[str, Any]] = {
        str(t.id): {
            "team_id": str(t.id),
            "team_name": t.team_name,
            "played": 0,
            "won": 0,
            "lost": 0,
            "tied": 0,
            "points": 0,
            "runs_for": 0,
            "balls_for": 0,
            "runs_against": 0,
            "balls_against": 0,
            "nrr": 0.0,
        }
        for t in teams
    }

    walkover_pts = load_walkover_points()
    for fx in fixtures:
        if fx.stage != FixtureStage.LEAGUE or fx.status != FixtureStatus.COMPLETED or not fx.scorecard:
            continue

        h_id = str(fx.home_team_id)
        a_id = str(fx.away_team_id)
        if h_id not in stats or a_id not in stats:
            continue

        if fx.scorecard.get("void"):
            stats[h_id]["played"] += 1
            stats[a_id]["played"] += 1
            continue

        if fx.scorecard.get("forfeit"):
            stats[h_id]["played"] += 1
            stats[a_id]["played"] += 1
            if str(fx.winner_team_id) == h_id:
                stats[h_id]["won"] += 1
                stats[h_id]["points"] += walkover_pts
                stats[a_id]["lost"] += 1
            elif str(fx.winner_team_id) == a_id:
                stats[a_id]["won"] += 1
                stats[a_id]["points"] += walkover_pts
                stats[h_id]["lost"] += 1
            continue

        inns = fx.scorecard.get("innings", [])
        if not inns:
            continue

        stats[h_id]["played"] += 1
        stats[a_id]["played"] += 1

        if fx.winner_team_id is None:
            stats[h_id]["tied"] += 1
            stats[a_id]["tied"] += 1
            stats[h_id]["points"] += 1
            stats[a_id]["points"] += 1
        elif str(fx.winner_team_id) == h_id:
            stats[h_id]["won"] += 1
            stats[h_id]["points"] += 2
            stats[a_id]["lost"] += 1
        else:
            stats[a_id]["won"] += 1
            stats[a_id]["points"] += 2
            stats[h_id]["lost"] += 1

        max_balls = 300 if fmt == MatchFormat.ODI else 120
        for inn in inns:
            bat_id = str(inn["batting_team_id"])
            bowl_id = str(inn["bowling_team_id"])
            # In limited-overs NRR, all-out innings counts as full quota balls
            balls = (
                max_balls
                if (fmt != MatchFormat.TEST and inn["wickets"] >= 10)
                else int(inn["legal_balls"])
            )
            runs = int(inn["runs"])
            if bat_id in stats:
                stats[bat_id]["runs_for"] += runs
                stats[bat_id]["balls_for"] += balls
            if bowl_id in stats:
                stats[bowl_id]["runs_against"] += runs
                stats[bowl_id]["balls_against"] += balls

    table = []
    for row in stats.values():
        rr_for = (row["runs_for"] / (row["balls_for"] / 6.0)) if row["balls_for"] > 0 else 0.0
        rr_against = (
            (row["runs_against"] / (row["balls_against"] / 6.0))
            if row["balls_against"] > 0
            else 0.0
        )
        row["nrr"] = round(rr_for - rr_against, 3)
        table.append(row)

    table.sort(key=lambda r: (r["points"], r["nrr"], r["won"]), reverse=True)
    return table


async def start_season(
    db: AsyncSession,
    league_id: uuid.UUID,
    user: User,
    *,
    force: bool = False,
) -> Season:
    league = await db.scalar(
        select(League).where(League.id == league_id).options(selectinload(League.teams))
    )
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")
    if league.commissioner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the commissioner can start the season.",
        )

    existing = await db.scalar(select(Season).where(Season.league_id == league_id))
    if existing is not None:
        return existing

    draft_session = await db.scalar(
        select(DraftSession).where(DraftSession.league_id == league_id)
    )
    if draft_session is None or draft_session.status != DraftStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Draft must be completed before starting the season.",
        )

    active_teams = [t for t in league.teams if not t.is_kicked]
    rules = league.rules or {}
    pool_cfg = load_auction_pool_config()
    min_squad = int(rules.get("min_squad", pool_cfg.get("min_squad", 15)))
    role_mins = rules.get("role_minimums") or {}

    incomplete_teams: list[str] = []
    for t in active_teams:
        squad = await get_team_squad(db, league.id, t.id)
        if len(squad) < min_squad:
            incomplete_teams.append(f"{t.team_name} ({len(squad)}/{min_squad})")
            continue
        rcounts: dict[str, int] = {}
        for s in squad:
            rcounts[s["primary_role"]] = rcounts.get(s["primary_role"], 0) + 1
        unmet = []
        for s_role in AUCTION_SET_ORDER:
            p_role = SET_TO_PRIMARY_ROLE[s_role]
            req = int(role_mins.get(p_role, 0))
            if rcounts.get(p_role, 0) < req:
                unmet.append(f"{p_role} {rcounts.get(p_role, 0)}/{req}")
        if unmet:
            incomplete_teams.append(f"{t.team_name} (missing {', '.join(unmet)})")

    if incomplete_teams and not force:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Cannot start season until all teams meet minimum squad and role minimums: "
                + "; ".join(incomplete_teams)
            ),
        )
    if incomplete_teams and force:
        db.add(
            LeagueAuditLog(
                league_id=league.id,
                actor_user_id=user.id,
                action="SEASON_FORCE_START",
                details={"incomplete_teams": incomplete_teams},
            )
        )

    pairings = generate_round_robin_pairings([t.id for t in active_teams])

    season = Season(league_id=league.id, status=SeasonStatus.ROUND_ROBIN)
    db.add(season)
    await db.flush()

    now = datetime.now(UTC)
    pitches = [PitchType.FLAT.value, PitchType.SEAMING.value, PitchType.TURNING.value]
    rng = random.Random(int(league.id.int & 0x7FFFFFFF))
    lock_mins = int(rules.get("lineup_lock_minutes", 30))

    for rnd, home_id, away_id in pairings:
        sched_at = now + timedelta(minutes=max(rnd * 2, lock_mins + rnd * 2))
        db.add(
            Fixture(
                season_id=season.id,
                round_number=rnd,
                stage=FixtureStage.LEAGUE,
                home_team_id=home_id,
                away_team_id=away_id,
                pitch_type=rng.choice(pitches),
                scheduled_at=sched_at,
                lineup_lock_at=sched_at - timedelta(minutes=lock_mins),
                status=FixtureStatus.SCHEDULED,
                seed=rng.randint(1, 2_000_000_000),
            )
        )

    league.status = LeagueStatus.IN_SEASON
    await db.commit()
    await db.refresh(season)
    return season


async def get_team_squad(
    db: AsyncSession, league_id: uuid.UUID, team_id: uuid.UUID
) -> list[dict[str, Any]]:
    session = await db.scalar(select(DraftSession).where(DraftSession.league_id == league_id))
    if session is None:
        return []
    rows = (
        await db.execute(
            select(DraftPick, Player, PlayerRating)
            .join(Player, Player.id == DraftPick.player_id)
            .join(
                PlayerRating,
                (PlayerRating.player_id == Player.id)
                & (PlayerRating.snapshot_id == session.snapshot_id),
            )
            .where(DraftPick.session_id == session.id, DraftPick.team_id == team_id)
            .order_by(DraftPick.pick_number.asc())
        )
    ).all()
    return [
        {
            "player_id": str(p.id),
            "name": p.name,
            "primary_role": p.primary_role,
            "auction_role": p.auction_role,
            "bowling_type": r.bowling_type,
            "primary_overall": r.primary_overall,
            "bat_power": r.bat_power,
            "bat_tempo": r.bat_tempo,
            "bat_consistency": r.bat_consistency,
            "bowl_wicket_taking": r.bowl_wicket_taking,
            "bowl_control": r.bowl_control,
            "fielding": r.fielding,
            "keeping": r.keeping,
            "form": r.form,
            "rating": r,
        }
        for _, p, r in rows
    ]


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def load_min_bowling_rating() -> int:
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "rating_formulas.yaml"
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return int((data.get("lineup_validation") or {}).get("min_bowling_rating", 35))
    return 35


def load_walkover_points() -> int:
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "rating_formulas.yaml"
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return int((data.get("lineup_validation") or {}).get("walkover_points", 2))
    return 2


def is_wicketkeeper_entry(entry: dict[str, Any]) -> bool:
    return entry.get("primary_role") == "wk" or int(entry.get("keeping", 0)) >= 40


def is_bowler_option_entry(entry: dict[str, Any], min_bowling_rating: int) -> bool:
    role = entry.get("primary_role", "")
    btype = entry.get("bowling_type", "none")
    if role not in {"pace", "spin", "all_rounder"} and btype == "none":
        return False
    bowl_score = max(int(entry.get("bowl_wicket_taking", 0)), int(entry.get("bowl_control", 0)))
    return bowl_score >= min_bowling_rating


def validate_lineup_payload(
    squad: list[dict[str, Any]],
    fmt: MatchFormat,
    playing_xi: list[str],
    captain_id: str | None = None,
    vice_captain_id: str | None = None,
    bowler_indices: list[int] | None = None,
    bowling_plan: dict[str, Any] | None = None,
    *,
    require_captains: bool = True,
    min_bowling_rating: int | None = None,
) -> tuple[list[str], list[int], dict[str, Any]]:
    min_bwl_rating = load_min_bowling_rating() if min_bowling_rating is None else min_bowling_rating
    squad_by_id = {s["player_id"]: s for s in squad}
    errors: dict[str, str] = {}

    if len(playing_xi) != 11:
        errors["playing_xi"] = f"Lineup must contain exactly 11 players (got {len(playing_xi)})."
    elif len(set(playing_xi)) != 11:
        errors["playing_xi"] = "Lineup cannot contain duplicate players."
    else:
        not_in_squad = [pid for pid in playing_xi if pid not in squad_by_id]
        if not_in_squad:
            errors["playing_xi"] = "Lineup contains players not in your drafted roster."
        else:
            injured = [
                squad_by_id[pid]["name"]
                for pid in playing_xi
                if squad_by_id[pid].get("is_injured") or int(squad_by_id[pid].get("form", 50)) <= 0
            ]
            if injured:
                errors["playing_xi"] = f"Injured/unavailable players cannot be selected: {', '.join(injured)}."

    valid_xi_entries = [squad_by_id[pid] for pid in playing_xi if pid in squad_by_id]
    if len(playing_xi) == 11 and len(valid_xi_entries) == 11:
        if not any(is_wicketkeeper_entry(e) for e in valid_xi_entries):
            errors["wicketkeeper"] = "Lineup must include at least 1 wicketkeeper."

    # Resolve/validate captain & vice-captain
    if require_captains:
        if not captain_id or captain_id not in playing_xi:
            errors["captain_id"] = "Captain must be selected from the Playing XI."
        if not vice_captain_id or vice_captain_id not in playing_xi:
            errors["vice_captain_id"] = "Vice-Captain must be selected from the Playing XI."
        if captain_id and vice_captain_id and captain_id == vice_captain_id:
            errors["vice_captain_id"] = "Captain and Vice-Captain must be different players."
    else:
        if captain_id and captain_id not in playing_xi:
            errors["captain_id"] = "Captain must be selected from the Playing XI."
        if vice_captain_id and vice_captain_id not in playing_xi:
            errors["vice_captain_id"] = "Vice-Captain must be selected from the Playing XI."
        if captain_id and vice_captain_id and captain_id == vice_captain_id:
            errors["vice_captain_id"] = "Captain and Vice-Captain must be different players."

    # Validate bowling options
    req_bowlers = 4 if fmt == MatchFormat.TEST else 5
    resolved_bowlers = list(bowler_indices) if bowler_indices is not None else [
        idx for idx, e in enumerate(valid_xi_entries) if is_bowler_option_entry(e, min_bwl_rating)
    ]
    if any(i < 0 or i >= len(playing_xi) for i in resolved_bowlers):
        errors["bowler_indices"] = "Bowler indices must be between 0 and 10."
    else:
        unique_bwl = list(dict.fromkeys(resolved_bowlers))
        if len(unique_bwl) < req_bowlers:
            errors["bowler_indices"] = (
                f"{fmt.value} requires at least {req_bowlers} bowling options (got {len(unique_bwl)})."
            )
        elif len(valid_xi_entries) == 11:
            non_bowlers = [
                valid_xi_entries[i]["name"]
                for i in unique_bwl
                if not is_bowler_option_entry(valid_xi_entries[i], min_bwl_rating)
            ]
            if non_bowlers:
                errors["bowler_indices"] = (
                    f"Selected bowlers must be bowlers/all-rounders with bowling rating >= {min_bwl_rating}: "
                    f"{', '.join(non_bowlers)}."
                )
        resolved_bowlers = unique_bwl

    # Validate bowling_plan format rules
    plan = dict(bowling_plan or {})
    over_assignments = plan.get("over_assignments") or {}
    if isinstance(over_assignments, dict) and over_assignments:
        max_overs = 4 if fmt == MatchFormat.T20 else (10 if fmt == MatchFormat.ODI else 999)
        for pid, overs in over_assignments.items():
            if pid not in playing_xi:
                errors["bowling_plan"] = "Bowling plan contains a player not in Playing XI."
                break
            if int(overs) > max_overs:
                errors["bowling_plan"] = f"{fmt.value} allows at most {max_overs} overs per bowler."
                break

    if errors:
        first_msg = next(iter(errors.values()))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"message": first_msg, "errors": errors},
        )

    norm_plan = {
        "opening_bowlers": [p for p in (plan.get("opening_bowlers") or []) if p in playing_xi][:2],
        "death_bowlers": [p for p in (plan.get("death_bowlers") or []) if p in playing_xi][:2],
        "over_assignments": over_assignments,
    }
    return list(playing_xi), resolved_bowlers, norm_plan


async def _get_last_lineup(
    db: AsyncSession, league_id: uuid.UUID, team_id: uuid.UUID, exclude_fixture_id: uuid.UUID | None = None
) -> Lineup | None:
    stmt = (
        select(Lineup)
        .join(Fixture, Fixture.id == Lineup.fixture_id)
        .join(Season, Season.id == Fixture.season_id)
        .where(Season.league_id == league_id, Lineup.team_id == team_id)
    )
    if exclude_fixture_id is not None:
        stmt = stmt.where(Lineup.fixture_id != exclude_fixture_id)
    stmt = stmt.order_by(desc(Lineup.updated_at)).limit(1)
    return await db.scalar(stmt)


def serialize_lineup(lineup: Lineup) -> dict[str, Any]:
    return {
        "id": str(lineup.id),
        "fixture_id": str(lineup.fixture_id),
        "team_id": str(lineup.team_id),
        "user_id": str(lineup.user_id) if lineup.user_id else None,
        "playing_xi": lineup.player_ids,
        "player_ids": lineup.player_ids,
        "bowler_indices": lineup.bowler_indices,
        "captain_id": lineup.captain_id,
        "vice_captain_id": lineup.vice_captain_id,
        "bowling_plan": lineup.bowling_plan or {},
        "status": lineup.status,
        "is_locked": lineup.is_locked,
        "updated_at": lineup.updated_at.isoformat() if lineup.updated_at else None,
    }


def _is_fixture_locked(fixture: Fixture, lineups: list[Lineup]) -> bool:
    if fixture.status != FixtureStatus.SCHEDULED:
        return True
    lock_at = _ensure_utc(fixture.lineup_lock_at)
    if lock_at is not None and datetime.now(UTC) >= lock_at:
        return True
    if lineups and all(l.is_locked or l.status == "LOCKED" for l in lineups) and len(lineups) >= 2:
        return True
    return False


async def get_lineup_context(
    db: AsyncSession,
    league_id: uuid.UUID,
    fixture_id: uuid.UUID,
    current_user: User,
    target_user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    league = await db.scalar(select(League).where(League.id == league_id))
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

    fixture = await db.scalar(
        select(Fixture)
        .where(Fixture.id == fixture_id)
        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
    )
    if fixture is None or fixture.season.league_id != league_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")

    caller_team = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.league_id == league_id,
            LeagueTeam.user_id == current_user.id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if caller_team is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not a member of this league.")

    locked = _is_fixture_locked(fixture, list(fixture.lineups))

    # Enforce privacy: before lock, user can only read their own lineup
    if target_user_id is not None and target_user_id != current_user.id and not locked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot view another manager's lineup before match lock.",
        )

    view_team = caller_team
    if target_user_id is not None and target_user_id != current_user.id:
        other_team = await db.scalar(
            select(LeagueTeam).where(
                LeagueTeam.league_id == league_id,
                LeagueTeam.user_id == target_user_id,
                LeagueTeam.is_kicked.is_(False),
            )
        )
        if other_team is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target team not found.")
        view_team = other_team

    if view_team.id not in (fixture.home_team_id, fixture.away_team_id) and not locked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your team is not playing in this fixture.",
        )

    squad = await get_team_squad(db, league_id, view_team.id)
    squad_out = [{k: v for k, v in s.items() if k != "rating"} for s in squad]

    existing = next((l for l in fixture.lineups if l.team_id == view_team.id), None)
    last_l = await _get_last_lineup(db, league_id, view_team.id, exclude_fixture_id=fixture.id)
    min_bwl_rating = load_min_bowling_rating()

    reopened = str(view_team.id) in (fixture.reopened_team_ids or [])
    lock_at = _ensure_utc(fixture.lineup_lock_at)
    team_locked = locked
    if reopened and fixture.status == FixtureStatus.SCHEDULED and (lock_at is None or datetime.now(UTC) < lock_at):
        team_locked = False

    last_lineup_payload: dict[str, Any] | None = None
    if last_l is not None:
        try:
            xi, bwl, plan = validate_lineup_payload(
                squad,
                league.format,
                last_l.player_ids,
                last_l.captain_id or last_l.player_ids[0],
                last_l.vice_captain_id or last_l.player_ids[1],
                last_l.bowler_indices,
                last_l.bowling_plan,
                min_bowling_rating=min_bwl_rating,
            )
            last_lineup_payload = {
                "playing_xi": xi,
                "bowler_indices": bwl,
                "captain_id": last_l.captain_id or xi[0],
                "vice_captain_id": last_l.vice_captain_id or xi[1],
                "bowling_plan": plan,
            }
        except HTTPException:
            last_lineup_payload = None

    opponent_lineup_out: dict[str, Any] | None = None
    if locked:
        opp_id = (
            fixture.away_team_id if view_team.id == fixture.home_team_id else fixture.home_team_id
        )
        opp_l = next((l for l in fixture.lineups if l.team_id == opp_id), None)
        if opp_l is not None:
            opp_squad = await get_team_squad(db, league_id, opp_id)
            opp_names = {s["player_id"]: s for s in opp_squad}
            opp_data = serialize_lineup(opp_l)
            opp_data["players"] = [
                {
                    "player_id": pid,
                    "name": opp_names[pid]["name"] if pid in opp_names else "Unknown",
                    "primary_role": opp_names[pid]["primary_role"] if pid in opp_names else "",
                    "primary_overall": opp_names[pid]["primary_overall"] if pid in opp_names else 0,
                }
                for pid in opp_l.player_ids
            ]
            opponent_lineup_out = opp_data

    return {
        "fixture_id": str(fixture.id),
        "league_id": str(league_id),
        "format": league.format.value,
        "lineup_lock_at": _ensure_utc(fixture.lineup_lock_at).isoformat()
        if fixture.lineup_lock_at
        else None,
        "scheduled_at": _ensure_utc(fixture.scheduled_at).isoformat(),
        "is_locked": team_locked,
        "is_saved": existing is not None,
        "min_bowling_rating": min_bwl_rating,
        "lineup": {**serialize_lineup(existing), "is_saved": True} if existing else None,
        "last_lineup": last_lineup_payload,
        "opponent_lineup": opponent_lineup_out,
        "squad": squad_out,
    }


async def set_lineup(
    db: AsyncSession,
    fixture_id: uuid.UUID,
    user: User,
    player_ids: list[str],
    bowler_indices: list[int] | None = None,
    *,
    captain_id: str | None = None,
    vice_captain_id: str | None = None,
    bowling_plan: dict[str, Any] | None = None,
    require_captains: bool = False,
) -> Lineup:
    fixture = await db.scalar(
        select(Fixture)
        .where(Fixture.id == fixture_id)
        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
    )
    if fixture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")
    if fixture.status != FixtureStatus.SCHEDULED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Lineup is locked because the match has started or finished.",
        )
    lock_at = _ensure_utc(fixture.lineup_lock_at)
    if lock_at is not None and datetime.now(UTC) >= lock_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Lineup is locked for this match.",
        )

    team = await db.scalar(
        select(LeagueTeam).where(
            LeagueTeam.league_id == fixture.season.league_id,
            LeagueTeam.user_id == user.id,
            LeagueTeam.is_kicked.is_(False),
        )
    )
    if team is None or team.id not in (fixture.home_team_id, fixture.away_team_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your team is not playing in this fixture.",
        )

    league = await db.scalar(select(League).where(League.id == fixture.season.league_id))
    fmt = league.format if league is not None else MatchFormat.T20
    squad = await get_team_squad(db, fixture.season.league_id, team.id)

    valid_xi, valid_bowlers, norm_plan = validate_lineup_payload(
        squad,
        fmt,
        player_ids,
        captain_id=captain_id,
        vice_captain_id=vice_captain_id,
        bowler_indices=bowler_indices,
        bowling_plan=bowling_plan,
        require_captains=require_captains,
    )

    resolved_cap = captain_id or valid_xi[0]
    resolved_vc = vice_captain_id or (valid_xi[1] if valid_xi[1] != resolved_cap else valid_xi[0])

    existing = await db.scalar(
        select(Lineup).where(Lineup.fixture_id == fixture_id, Lineup.team_id == team.id)
    )
    reopened = str(team.id) in (fixture.reopened_team_ids or [])
    if existing is not None:
        if (existing.is_locked or existing.status == "LOCKED") and not reopened:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Lineup is locked."
            )
        existing.league_id = fixture.season.league_id
        existing.user_id = user.id
        existing.player_ids = valid_xi
        existing.bowler_indices = valid_bowlers
        existing.captain_id = resolved_cap
        existing.vice_captain_id = resolved_vc
        existing.bowling_plan = norm_plan
        existing.status = "DRAFT"
        existing.is_locked = False
        existing.updated_at = datetime.now(UTC)
        lineup = existing
    else:
        lineup = Lineup(
            league_id=fixture.season.league_id,
            fixture_id=fixture_id,
            team_id=team.id,
            user_id=user.id,
            player_ids=valid_xi,
            bowler_indices=valid_bowlers,
            captain_id=resolved_cap,
            vice_captain_id=resolved_vc,
            bowling_plan=norm_plan,
            status="DRAFT",
            is_locked=False,
        )
        db.add(lineup)

    if reopened and fixture.reopened_team_ids:
        fixture.reopened_team_ids = [tid for tid in fixture.reopened_team_ids if tid != str(team.id)]

    await db.commit()
    await db.refresh(lineup)
    return lineup


async def lock_fixture_lineups(
    db: AsyncSession, fixture_id: uuid.UUID
) -> tuple[Fixture, Lineup | None, Lineup | None, bool]:
    """Lock only user-saved lineups for a fixture. Never auto-fill missing lineups."""
    fixture = await db.scalar(
        select(Fixture)
        .where(Fixture.id == fixture_id)
        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
    )
    if fixture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")

    newly_locked = False
    locked_map: dict[uuid.UUID, Lineup | None] = {
        fixture.home_team_id: None,
        fixture.away_team_id: None,
    }

    for tid in (fixture.home_team_id, fixture.away_team_id):
        existing = next((l for l in fixture.lineups if l.team_id == tid), None)
        if existing is None:
            continue
        if existing.is_locked and existing.status == "LOCKED":
            locked_map[tid] = existing
            continue
        newly_locked = True
        existing.status = "LOCKED"
        existing.is_locked = True
        existing.updated_at = datetime.now(UTC)
        locked_map[tid] = existing

    if newly_locked:
        await db.commit()
        for l in locked_map.values():
            if l is not None:
                await db.refresh(l)
    return fixture, locked_map[fixture.home_team_id], locked_map[fixture.away_team_id], newly_locked


async def override_fixture_lineup_lock(
    db: AsyncSession,
    league_id: uuid.UUID,
    fixture_id: uuid.UUID,
    user: User,
    *,
    extend_minutes: int | None = None,
    reopen_team_id: uuid.UUID | None = None,
) -> Fixture:
    """Commissioner-only override to extend lineup_lock_at or reopen a team's lineup before sim."""
    league = await db.scalar(select(League).where(League.id == league_id))
    if league is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")
    if league.commissioner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the commissioner can override lineup locks.",
        )

    fixture = await db.scalar(
        select(Fixture)
        .where(Fixture.id == fixture_id)
        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
    )
    if fixture is None or fixture.season.league_id != league_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")
    if fixture.status != FixtureStatus.SCHEDULED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot override lock after the match has already been simulated.",
        )

    now = datetime.now(UTC)
    details: dict[str, Any] = {"fixture_id": str(fixture.id)}

    if extend_minutes is not None and extend_minutes > 0:
        base_lock = _ensure_utc(fixture.lineup_lock_at) or now
        new_lock = max(base_lock, now) + timedelta(minutes=extend_minutes)
        fixture.lineup_lock_at = new_lock
        sched = _ensure_utc(fixture.scheduled_at)
        if sched is None or sched <= new_lock:
            fixture.scheduled_at = new_lock + timedelta(minutes=5)
        fixture.reminders_sent = [
            t for t in (fixture.reminders_sent or []) if (new_lock - now).total_seconds() / 60.0 < t
        ]
        details["extend_minutes"] = extend_minutes
        details["new_lineup_lock_at"] = new_lock.isoformat()

    if reopen_team_id is not None:
        if reopen_team_id not in (fixture.home_team_id, fixture.away_team_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Team is not playing in this fixture.",
            )
        reopened = set(fixture.reopened_team_ids or [])
        reopened.add(str(reopen_team_id))
        fixture.reopened_team_ids = sorted(reopened)
        existing = next((l for l in fixture.lineups if l.team_id == reopen_team_id), None)
        if existing is not None:
            existing.is_locked = False
            existing.status = "DRAFT"
        details["reopen_team_id"] = str(reopen_team_id)

    db.add(
        LeagueAuditLog(
            league_id=league_id,
            actor_user_id=user.id,
            action="LINEUP_LOCK_OVERRIDE",
            details=details,
        )
    )
    await db.commit()
    await db.refresh(fixture)
    return fixture


def _to_sim_player(entry: dict[str, Any]) -> SimPlayer:
    r: PlayerRating = entry["rating"]
    return SimPlayer(
        player_id=entry["player_id"],
        name=entry["name"],
        primary_role=entry["primary_role"],
        bowling_type=r.bowling_type,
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
    )


async def simulate_fixture_and_advance(db: AsyncSession, fixture_id: uuid.UUID) -> Fixture:
    fixture = await db.scalar(
        select(Fixture)
        .where(Fixture.id == fixture_id)
        .options(selectinload(Fixture.season), selectinload(Fixture.lineups))
    )
    if fixture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")
    if fixture.status == FixtureStatus.COMPLETED:
        return fixture

    season = fixture.season
    league_id = season.league_id
    teams = (
        await db.scalars(select(LeagueTeam).where(LeagueTeam.league_id == league_id))
    ).all()
    team_map = {t.id: t for t in teams}

    home_lineup = next(
        (l for l in fixture.lineups if l.team_id == fixture.home_team_id and l.is_locked and l.status == "LOCKED"),
        None,
    )
    away_lineup = next(
        (l for l in fixture.lineups if l.team_id == fixture.away_team_id and l.is_locked and l.status == "LOCKED"),
        None,
    )

    if home_lineup is None and away_lineup is None:
        fixture.status = FixtureStatus.COMPLETED
        fixture.winner_team_id = None
        fixture.result_summary = "Match void (both teams missed lineup lock)"
        fixture.scorecard = {"forfeit": False, "void": True, "innings": []}
        await db.flush()
        await _maybe_advance_playoffs(db, season, teams)
        await db.commit()
        await db.refresh(fixture)
        return fixture

    if home_lineup is None or away_lineup is None:
        loser_id = fixture.home_team_id if home_lineup is None else fixture.away_team_id
        winner_id = fixture.away_team_id if home_lineup is None else fixture.home_team_id
        winner_name = team_map[winner_id].team_name if winner_id in team_map else "Opponent"
        loser_name = team_map[loser_id].team_name if loser_id in team_map else "Team"
        fixture.status = FixtureStatus.COMPLETED
        fixture.winner_team_id = winner_id
        fixture.result_summary = f"{winner_name} won by forfeit ({loser_name} missed lineup lock)"
        fixture.scorecard = {
            "forfeit": True,
            "void": False,
            "forfeiting_team_id": str(loser_id),
            "innings": [],
        }
        await db.flush()
        await _maybe_advance_playoffs(db, season, teams)
        await db.commit()
        await db.refresh(fixture)
        return fixture

    async def _prepare_sim_team(team_id: uuid.UUID, lineup: Lineup) -> SimTeam:
        squad = await get_team_squad(db, league_id, team_id)
        squad_by_id = {s["player_id"]: s for s in squad}
        p_ids = lineup.player_ids
        b_idx = lineup.bowler_indices

        sim_players = [_to_sim_player(squad_by_id[pid]) for pid in p_ids]
        return SimTeam(
            team_id=str(team_id),
            name=team_map[team_id].team_name,
            lineup=sim_players,
            bowler_indices=b_idx,
        )

    home_sim = await _prepare_sim_team(fixture.home_team_id, home_lineup)
    away_sim = await _prepare_sim_team(fixture.away_team_id, away_lineup)

    league = await db.scalar(select(League).where(League.id == league_id))
    fmt = league.format if league is not None else MatchFormat.T20
    if fmt == MatchFormat.ODI:
        result = simulate_odi_match(
            home_sim, away_sim, seed=fixture.seed, pitch_type=PitchType(fixture.pitch_type)
        )
    elif fmt == MatchFormat.TEST:
        result = simulate_test_match(
            home_sim, away_sim, seed=fixture.seed, pitch_type=PitchType(fixture.pitch_type)
        )
    else:
        result = simulate_t20_match(
            home_sim, away_sim, seed=fixture.seed, pitch_type=PitchType(fixture.pitch_type)
        )

    fixture.status = FixtureStatus.COMPLETED
    fixture.winner_team_id = uuid.UUID(result.winner_team_id) if result.winner_team_id else None
    fixture.result_summary = result.result_summary
    fixture.scorecard = {
        "innings": [
            {
                **asdict(inn),
                "overs_str": inn.overs_str,
                "batters": [
                    {**asdict(b), "strike_rate": b.strike_rate} for b in inn.batters
                ],
                "bowlers": [
                    {**asdict(b), "overs_str": b.overs_str, "economy": b.economy}
                    for b in inn.bowlers
                ],
            }
            for inn in result.innings
        ]
    }

    for idx, ev in enumerate(result.ball_log, start=1):
        db.add(
            MatchBallEvent(
                fixture_id=fixture.id,
                seq=idx,
                innings=ev.innings,
                over=ev.over,
                ball_in_over=ev.ball_in_over,
                phase=ev.phase,
                batter_name=ev.batter_name,
                bowler_name=ev.bowler_name,
                outcome=ev.outcome,
                runs_batter=ev.runs_batter,
                runs_extras=ev.runs_extras,
                is_wicket=ev.is_wicket,
                wicket_kind=ev.wicket_kind,
                total_score=ev.total_score,
                total_wickets=ev.total_wickets,
            )
        )

    await db.flush()
    await _maybe_advance_playoffs(db, season, teams)
    await db.commit()
    await db.refresh(fixture)
    return fixture


async def _maybe_advance_playoffs(
    db: AsyncSession, season: Season, teams: list[LeagueTeam]
) -> None:
    fixtures = (
        await db.scalars(select(Fixture).where(Fixture.season_id == season.id))
    ).all()
    if any(f.status != FixtureStatus.COMPLETED for f in fixtures):
        return

    now = datetime.now(UTC)
    rng = random.Random(int(season.id.int & 0x7FFFFFFF))
    pitches = [PitchType.FLAT.value, PitchType.SEAMING.value, PitchType.TURNING.value]

    if season.status == SeasonStatus.ROUND_ROBIN:
        standings = compute_standings(teams, list(fixtures))
        top4 = [uuid.UUID(r["team_id"]) for r in standings[:4]]
        max_rnd = max((f.round_number for f in fixtures), default=0)
        season.status = SeasonStatus.PLAYOFFS
        sched_semi = now + timedelta(minutes=35)
        db.add(
            Fixture(
                season_id=season.id,
                round_number=max_rnd + 1,
                stage=FixtureStage.SEMI_1,
                home_team_id=top4[0],
                away_team_id=top4[3],
                pitch_type=rng.choice(pitches),
                scheduled_at=sched_semi,
                lineup_lock_at=sched_semi - timedelta(minutes=30),
                status=FixtureStatus.SCHEDULED,
                seed=rng.randint(1, 2_000_000_000),
            )
        )
        db.add(
            Fixture(
                season_id=season.id,
                round_number=max_rnd + 1,
                stage=FixtureStage.SEMI_2,
                home_team_id=top4[1],
                away_team_id=top4[2],
                pitch_type=rng.choice(pitches),
                scheduled_at=sched_semi,
                lineup_lock_at=sched_semi - timedelta(minutes=30),
                status=FixtureStatus.SCHEDULED,
                seed=rng.randint(1, 2_000_000_000),
            )
        )
    elif season.status == SeasonStatus.PLAYOFFS:
        final = next((f for f in fixtures if f.stage == FixtureStage.FINAL), None)
        if final is None:
            semi1 = next(f for f in fixtures if f.stage == FixtureStage.SEMI_1)
            semi2 = next(f for f in fixtures if f.stage == FixtureStage.SEMI_2)
            w1 = semi1.winner_team_id or semi1.home_team_id
            w2 = semi2.winner_team_id or semi2.home_team_id
            max_rnd = max(f.round_number for f in fixtures)
            sched_final = now + timedelta(minutes=35)
            db.add(
                Fixture(
                    season_id=season.id,
                    round_number=max_rnd + 1,
                    stage=FixtureStage.FINAL,
                    home_team_id=w1,
                    away_team_id=w2,
                    pitch_type=rng.choice(pitches),
                    scheduled_at=sched_final,
                    lineup_lock_at=sched_final - timedelta(minutes=30),
                    status=FixtureStatus.SCHEDULED,
                    seed=rng.randint(1, 2_000_000_000),
                )
            )
        else:
            season.status = SeasonStatus.COMPLETED
            season.champion_team_id = final.winner_team_id or final.home_team_id
            league = await db.scalar(select(League).where(League.id == season.league_id))
            if league is not None:
                league.status = LeagueStatus.COMPLETED
