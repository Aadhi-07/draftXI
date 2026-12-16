import random

from app.sim.models import (
    BallEvent,
    BatterInningsStats,
    BowlerInningsStats,
    InningsScorecard,
    MatchResult,
    PitchType,
    SimPlayer,
    SimTeam,
)
from app.sim.probabilities import OUTCOMES, compute_ball_probabilities


def _phase_for_over(over: int) -> str:
    if over < 6:
        return "powerplay"
    if over < 15:
        return "middle"
    return "death"


def _select_bowler_pool(team: SimTeam) -> list[int]:
    if team.bowler_indices is not None and len(team.bowler_indices) >= 5:
        return list(team.bowler_indices)

    pool = [
        i
        for i, p in enumerate(team.lineup)
        if p.primary_role in {"pace", "spin", "all_rounder"} or p.bowling_type in {"pace", "spin"}
    ]
    for i in range(len(team.lineup) - 1, -1, -1):
        if len(pool) >= 5:
            break
        if i not in pool:
            pool.append(i)
    return pool


def _pick_bowler(
    rng: random.Random,
    team: SimTeam,
    bowler_pool: list[int],
    overs_bowled: dict[int, int],
    last_bowler_idx: int | None,
    phase: str,
) -> int:
    eligible = [
        idx for idx in bowler_pool if overs_bowled.get(idx, 0) < 4 and idx != last_bowler_idx
    ]
    if not eligible:
        eligible = [idx for idx in bowler_pool if overs_bowled.get(idx, 0) < 4]

    weights = []
    for idx in eligible:
        p = team.lineup[idx]
        if phase == "powerplay":
            score = p.bowl_powerplay + 0.4 * p.bowl_wicket_taking
        elif phase == "death":
            score = p.bowl_death + 0.4 * p.bowl_control
        else:
            score = p.bowl_control + 0.4 * p.bowl_wicket_taking
        weights.append(max(1.0, score))

    return rng.choices(eligible, weights=weights, k=1)[0]


def _pick_wicket_kind(rng: random.Random, bowler: SimPlayer) -> str:
    if bowler.bowling_type == "spin":
        kinds = ["caught", "bowled", "lbw", "stumped", "run out"]
        weights = [0.50, 0.18, 0.16, 0.11, 0.05]
    else:
        kinds = ["caught", "bowled", "lbw", "run out"]
        weights = [0.58, 0.22, 0.15, 0.05]
    return rng.choices(kinds, weights=weights, k=1)[0]


def _simulate_innings(
    rng: random.Random,
    innings_num: int,
    batting_team: SimTeam,
    bowling_team: SimTeam,
    pitch_type: PitchType,
    target: int | None = None,
) -> tuple[InningsScorecard, list[BallEvent]]:
    assert len(batting_team.lineup) == 11, "T20 lineup must have 11 players"
    assert len(bowling_team.lineup) == 11, "T20 lineup must have 11 players"

    bat_stats = [
        BatterInningsStats(player_id=p.player_id, name=p.name) for p in batting_team.lineup
    ]
    bowler_pool = _select_bowler_pool(bowling_team)
    bowl_stats: dict[int, BowlerInningsStats] = {
        idx: BowlerInningsStats(
            player_id=bowling_team.lineup[idx].player_id,
            name=bowling_team.lineup[idx].name,
        )
        for idx in bowler_pool
    }
    overs_bowled: dict[int, int] = {idx: 0 for idx in bowler_pool}

    striker_idx = 0
    non_striker_idx = 1
    next_batter_idx = 2

    total_runs = 0
    total_wickets = 0
    total_legal_balls = 0
    total_extras = 0
    last_bowler_idx: int | None = None
    events: list[BallEvent] = []

    for over in range(20):
        if total_wickets >= 10:
            break
        if target is not None and total_runs >= target:
            break

        phase = _phase_for_over(over)
        bowler_idx = _pick_bowler(
            rng, bowling_team, bowler_pool, overs_bowled, last_bowler_idx, phase
        )
        bowler = bowling_team.lineup[bowler_idx]
        bw_stat = bowl_stats[bowler_idx]

        legal_in_over = 0
        while legal_in_over < 6:
            if total_wickets >= 10:
                break
            if target is not None and total_runs >= target:
                break

            batter = batting_team.lineup[striker_idx]
            bt_stat = bat_stats[striker_idx]
            is_chase_death = target is not None and over >= 14

            probs = compute_ball_probabilities(
                batter=batter,
                bowler=bowler,
                phase=phase,
                pitch_type=pitch_type,
                is_chase_death=is_chase_death,
            )
            outcome = rng.choices(OUTCOMES, weights=[probs[o] for o in OUTCOMES], k=1)[0]

            if outcome == "EX":
                is_wide = rng.random() < 0.78
                ex_label = "WD" if is_wide else "NB"
                total_runs += 1
                total_extras += 1
                bw_stat.runs_conceded += 1
                if is_wide:
                    bw_stat.wides += 1
                else:
                    bw_stat.noballs += 1
                events.append(
                    BallEvent(
                        innings=innings_num,
                        over=over,
                        ball_in_over=legal_in_over + 1,
                        phase=phase,
                        batter_id=batter.player_id,
                        batter_name=batter.name,
                        bowler_id=bowler.player_id,
                        bowler_name=bowler.name,
                        outcome=ex_label,
                        runs_batter=0,
                        runs_extras=1,
                        is_wicket=False,
                        total_score=total_runs,
                        total_wickets=total_wickets,
                    )
                )
                continue

            # Legal delivery
            legal_in_over += 1
            total_legal_balls += 1
            bt_stat.balls += 1
            bw_stat.legal_balls += 1

            if outcome == "W":
                wicket_kind = _pick_wicket_kind(rng, bowler)
                total_wickets += 1
                bt_stat.is_out = True
                bt_stat.dismissal = (
                    f"run out" if wicket_kind == "run out" else f"{wicket_kind} b {bowler.name}"
                )
                if wicket_kind != "run out":
                    bw_stat.wickets += 1

                events.append(
                    BallEvent(
                        innings=innings_num,
                        over=over,
                        ball_in_over=legal_in_over,
                        phase=phase,
                        batter_id=batter.player_id,
                        batter_name=batter.name,
                        bowler_id=bowler.player_id,
                        bowler_name=bowler.name,
                        outcome="W",
                        runs_batter=0,
                        runs_extras=0,
                        is_wicket=True,
                        wicket_kind=wicket_kind,
                        total_score=total_runs,
                        total_wickets=total_wickets,
                    )
                )
                if total_wickets < 10 and next_batter_idx < 11:
                    striker_idx = next_batter_idx
                    next_batter_idx += 1
            else:
                runs = int(outcome)
                total_runs += runs
                bt_stat.runs += runs
                bw_stat.runs_conceded += runs
                if runs == 4:
                    bt_stat.fours += 1
                elif runs == 6:
                    bt_stat.sixes += 1

                events.append(
                    BallEvent(
                        innings=innings_num,
                        over=over,
                        ball_in_over=legal_in_over,
                        phase=phase,
                        batter_id=batter.player_id,
                        batter_name=batter.name,
                        bowler_id=bowler.player_id,
                        bowler_name=bowler.name,
                        outcome=outcome,
                        runs_batter=runs,
                        runs_extras=0,
                        is_wicket=False,
                        total_score=total_runs,
                        total_wickets=total_wickets,
                    )
                )
                if runs % 2 == 1:
                    striker_idx, non_striker_idx = non_striker_idx, striker_idx

        if legal_in_over == 6:
            overs_bowled[bowler_idx] += 1
            last_bowler_idx = bowler_idx
            striker_idx, non_striker_idx = non_striker_idx, striker_idx

    scorecard = InningsScorecard(
        batting_team_id=batting_team.team_id,
        batting_team_name=batting_team.name,
        bowling_team_id=bowling_team.team_id,
        bowling_team_name=bowling_team.name,
        runs=total_runs,
        wickets=total_wickets,
        legal_balls=total_legal_balls,
        extras=total_extras,
        batters=bat_stats,
        bowlers=[b for b in bowl_stats.values() if b.legal_balls > 0 or b.wides > 0 or b.noballs > 0],
    )
    return scorecard, events


def simulate_t20_match(
    team_a: SimTeam,
    team_b: SimTeam,
    seed: int,
    pitch_type: PitchType = PitchType.FLAT,
) -> MatchResult:
    """Simulate a full 20-over T20 match deterministically using `seed`."""
    rng = random.Random(seed)

    # Toss decides who bats first
    if rng.random() < 0.5:
        first_bat, second_bat = team_a, team_b
    else:
        first_bat, second_bat = team_b, team_a

    inn1, events1 = _simulate_innings(
        rng=rng,
        innings_num=1,
        batting_team=first_bat,
        bowling_team=second_bat,
        pitch_type=pitch_type,
        target=None,
    )
    inn2, events2 = _simulate_innings(
        rng=rng,
        innings_num=2,
        batting_team=second_bat,
        bowling_team=first_bat,
        pitch_type=pitch_type,
        target=inn1.runs + 1,
    )

    if inn2.runs > inn1.runs:
        winner_id = second_bat.team_id
        winner_name = second_bat.name
        summary = f"{second_bat.name} won by {10 - inn2.wickets} wickets"
    elif inn1.runs > inn2.runs:
        winner_id = first_bat.team_id
        winner_name = first_bat.name
        summary = f"{first_bat.name} won by {inn1.runs - inn2.runs} runs"
    else:
        winner_id = None
        winner_name = None
        summary = "Match tied"

    return MatchResult(
        seed=seed,
        pitch_type=pitch_type,
        innings=[inn1, inn2],
        ball_log=events1 + events2,
        winner_team_id=winner_id,
        winner_team_name=winner_name,
        result_summary=summary,
    )
