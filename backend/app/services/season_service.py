import random
import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.draft import DraftPick, DraftSession, DraftStatus
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating
from app.models.season import (
    Fixture,
    FixtureStage,
    FixtureStatus,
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

    for fx in fixtures:
        if fx.stage != FixtureStage.LEAGUE or fx.status != FixtureStatus.COMPLETED or not fx.scorecard:
            continue
        inns = fx.scorecard.get("innings", [])
        if not inns:
            continue

        h_id = str(fx.home_team_id)
        a_id = str(fx.away_team_id)
        if h_id not in stats or a_id not in stats:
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


async def start_season(db: AsyncSession, league_id: uuid.UUID, user: User) -> Season:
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
    pairings = generate_round_robin_pairings([t.id for t in active_teams])

    season = Season(league_id=league.id, status=SeasonStatus.ROUND_ROBIN)
    db.add(season)
    await db.flush()

    now = datetime.now(UTC)
    pitches = [PitchType.FLAT.value, PitchType.SEAMING.value, PitchType.TURNING.value]
    rng = random.Random(int(league.id.int & 0x7FFFFFFF))

    for rnd, home_id, away_id in pairings:
        db.add(
            Fixture(
                season_id=season.id,
                round_number=rnd,
                stage=FixtureStage.LEAGUE,
                home_team_id=home_id,
                away_team_id=away_id,
                pitch_type=rng.choice(pitches),
                scheduled_at=now + timedelta(minutes=rnd * 2),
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
            "bowling_type": r.bowling_type,
            "primary_overall": r.primary_overall,
            "rating": r,
        }
        for _, p, r in rows
    ]


async def set_lineup(
    db: AsyncSession,
    fixture_id: uuid.UUID,
    user: User,
    player_ids: list[str],
    bowler_indices: list[int],
) -> Lineup:
    fixture = await db.scalar(
        select(Fixture).where(Fixture.id == fixture_id).options(selectinload(Fixture.season))
    )
    if fixture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture not found.")
    if fixture.status != FixtureStatus.SCHEDULED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lineup is locked because the match has started or finished.",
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

    if len(player_ids) != 11 or len(set(player_ids)) != 11:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lineup must contain exactly 11 unique players.",
        )
    if len(bowler_indices) < 5 or any(i < 0 or i >= 11 for i in bowler_indices):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Select at least 5 valid bowler indices (0-10).",
        )

    squad = await get_team_squad(db, fixture.season.league_id, team.id)
    squad_ids = {s["player_id"] for s in squad}
    if not set(player_ids).issubset(squad_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lineup contains players not in your drafted squad.",
        )

    existing = await db.scalar(
        select(Lineup).where(Lineup.fixture_id == fixture_id, Lineup.team_id == team.id)
    )
    if existing is not None:
        if existing.is_locked:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Lineup is locked."
            )
        existing.player_ids = player_ids
        existing.bowler_indices = bowler_indices
        existing.updated_at = datetime.now(UTC)
        lineup = existing
    else:
        lineup = Lineup(
            fixture_id=fixture_id,
            team_id=team.id,
            player_ids=player_ids,
            bowler_indices=bowler_indices,
        )
        db.add(lineup)

    await db.commit()
    await db.refresh(lineup)
    return lineup


def _auto_build_xi(squad: list[dict[str, Any]]) -> tuple[list[str], list[int]]:
    """Build a balanced 11-player batting order and >=5 bowler indices from a squad."""
    role_order = {"opener": 0, "wk": 1, "middle_order": 2, "all_rounder": 3, "spin": 4, "pace": 5}
    sorted_squad = sorted(
        squad,
        key=lambda s: (role_order.get(s["primary_role"], 9), -s["primary_overall"]),
    )
    xi = sorted_squad[:11]
    bowlers = [
        i
        for i, p in enumerate(xi)
        if p["primary_role"] in {"pace", "spin", "all_rounder"} or p["bowling_type"] != "none"
    ]
    for i in range(len(xi) - 1, -1, -1):
        if len(bowlers) >= 5:
            break
        if i not in bowlers:
            bowlers.append(i)
    return [p["player_id"] for p in xi], bowlers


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

    async def _prepare_sim_team(team_id: uuid.UUID) -> SimTeam:
        squad = await get_team_squad(db, league_id, team_id)
        squad_by_id = {s["player_id"]: s for s in squad}
        lineup = next((l for l in fixture.lineups if l.team_id == team_id), None)
        if lineup is None:
            p_ids, b_idx = _auto_build_xi(squad)
            lineup = Lineup(
                fixture_id=fixture.id,
                team_id=team_id,
                player_ids=p_ids,
                bowler_indices=b_idx,
                is_locked=True,
            )
            db.add(lineup)
        else:
            lineup.is_locked = True
            p_ids = lineup.player_ids
            b_idx = lineup.bowler_indices

        sim_players = [_to_sim_player(squad_by_id[pid]) for pid in p_ids]
        return SimTeam(
            team_id=str(team_id),
            name=team_map[team_id].team_name,
            lineup=sim_players,
            bowler_indices=b_idx,
        )

    home_sim = await _prepare_sim_team(fixture.home_team_id)
    away_sim = await _prepare_sim_team(fixture.away_team_id)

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
        db.add(
            Fixture(
                season_id=season.id,
                round_number=max_rnd + 1,
                stage=FixtureStage.SEMI_1,
                home_team_id=top4[0],
                away_team_id=top4[3],
                pitch_type=rng.choice(pitches),
                scheduled_at=now + timedelta(minutes=2),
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
                scheduled_at=now + timedelta(minutes=2),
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
            db.add(
                Fixture(
                    season_id=season.id,
                    round_number=max_rnd + 1,
                    stage=FixtureStage.FINAL,
                    home_team_id=w1,
                    away_team_id=w2,
                    pitch_type=rng.choice(pitches),
                    scheduled_at=now + timedelta(minutes=2),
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
