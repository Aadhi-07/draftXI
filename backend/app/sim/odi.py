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
from app.sim.probabilities import OUTCOMES, _norm
from app.sim.t20 import _pick_wicket_kind, _select_bowler_pool

ODI_PHASE_BASELINES: dict[str, dict[str, float]] = {
    "powerplay": {
        "0": 0.500,
        "1": 0.270,
        "2": 0.055,
        "3": 0.008,
        "4": 0.105,
        "6": 0.020,
        "W": 0.022,
        "EX": 0.020,
    },
    "middle": {
        "0": 0.430,
        "1": 0.390,
        "2": 0.070,
        "3": 0.010,
        "4": 0.055,
        "6": 0.013,
        "W": 0.017,
        "EX": 0.015,
    },
    "death": {
        "0": 0.290,
        "1": 0.360,
        "2": 0.095,
        "3": 0.012,
        "4": 0.115,
        "6": 0.060,
        "W": 0.043,
        "EX": 0.025,
    },
}


def _odi_phase(over: int) -> str:
    if over < 10:
        return "powerplay"
    if over < 40:
        return "middle"
    return "death"


def _odi_ball_probs(
    batter: SimPlayer,
    bowler: SimPlayer,
    phase: str,
    pitch_type: PitchType,
    is_chase_death: bool,
) -> dict[str, float]:
    base = dict(ODI_PHASE_BASELINES[phase])
    vs_type = batter.bat_vs_spin if bowler.bowling_type == "spin" else batter.bat_vs_pace
    bat_attack = (
        0.35 * _norm(batter.bat_tempo)
        + 0.30 * _norm(batter.bat_power)
        + 0.25 * _norm(vs_type)
        + 0.10 * _norm(batter.form)
    )
    if is_chase_death:
        bat_attack += 0.20 * _norm(batter.bat_clutch)

    bat_survival = (
        0.50 * _norm(batter.bat_consistency)
        + 0.35 * _norm(batter.bat_anchor)
        + 0.15 * _norm(vs_type)
    )
    bowl_phase_attr = (
        bowler.bowl_powerplay
        if phase == "powerplay"
        else bowler.bowl_death
        if phase == "death"
        else bowler.bowl_control
    )
    bowl_threat = 0.65 * _norm(bowler.bowl_wicket_taking) + 0.35 * _norm(bowl_phase_attr)
    bowl_tightness = 0.65 * _norm(bowler.bowl_control) + 0.35 * _norm(bowl_phase_attr)

    scoring_edge = bat_attack - 0.85 * bowl_tightness
    wicket_edge = bowl_threat - 0.80 * bat_survival

    pitch_scoring = 1.0
    pitch_wicket = 1.0
    if pitch_type == PitchType.FLAT:
        pitch_scoring, pitch_wicket = 1.10, 0.88
    elif pitch_type == PitchType.SEAMING:
        pitch_scoring = 0.92
        pitch_wicket = 1.18 if bowler.bowling_type == "pace" else 1.00
    elif pitch_type == PitchType.TURNING:
        pitch_scoring = 0.91
        pitch_wicket = 1.20 if bowler.bowling_type == "spin" else 1.00

    p = {
        "0": base["0"] * max(0.55, 1.0 - 0.20 * scoring_edge),
        "1": base["1"] * max(0.65, 1.0 + 0.08 * bat_survival - 0.06 * bowl_tightness),
        "2": base["2"] * max(0.60, 1.0 + 0.12 * scoring_edge),
        "3": base["3"] * max(0.50, 1.0 + 0.10 * scoring_edge),
        "4": base["4"] * max(0.45, (1.0 + 0.28 * scoring_edge) * pitch_scoring),
        "6": base["6"] * max(0.35, (1.0 + 0.35 * (_norm(batter.bat_power) - 0.7 * bowl_tightness)) * pitch_scoring),
        "W": base["W"] * max(0.40, (1.0 + 0.35 * wicket_edge) * pitch_wicket),
        "EX": base["EX"] * max(0.50, 1.0 - 0.25 * _norm(bowler.bowl_control)),
    }
    total = sum(p.values())
    return {k: v / total for k, v in p.items()}


def _pick_odi_bowler(
    rng: random.Random,
    team: SimTeam,
    bowler_pool: list[int],
    overs_bowled: dict[int, int],
    last_bowler_idx: int | None,
    phase: str,
) -> int:
    eligible = [
        idx for idx in bowler_pool if overs_bowled.get(idx, 0) < 10 and idx != last_bowler_idx
    ]
    if not eligible:
        eligible = [idx for idx in bowler_pool if overs_bowled.get(idx, 0) < 10]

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


def _simulate_odi_innings(
    rng: random.Random,
    innings_num: int,
    batting_team: SimTeam,
    bowling_team: SimTeam,
    pitch_type: PitchType,
    target: int | None = None,
) -> tuple[InningsScorecard, list[BallEvent]]:
    bat_stats = [
        BatterInningsStats(player_id=p.player_id, name=p.name) for p in batting_team.lineup
    ]
    bowler_pool = _select_bowler_pool(bowling_team)
    bowl_stats = {
        idx: BowlerInningsStats(
            player_id=bowling_team.lineup[idx].player_id,
            name=bowling_team.lineup[idx].name,
        )
        for idx in bowler_pool
    }
    overs_bowled = {idx: 0 for idx in bowler_pool}

    striker_idx, non_striker_idx, next_batter_idx = 0, 1, 2
    total_runs = total_wickets = total_legal_balls = total_extras = 0
    last_bowler_idx: int | None = None
    events: list[BallEvent] = []

    for over in range(50):
        if total_wickets >= 10 or (target is not None and total_runs >= target):
            break

        phase = _odi_phase(over)
        bowler_idx = _pick_odi_bowler(
            rng, bowling_team, bowler_pool, overs_bowled, last_bowler_idx, phase
        )
        bowler = bowling_team.lineup[bowler_idx]
        bw_stat = bowl_stats[bowler_idx]

        legal_in_over = 0
        while legal_in_over < 6:
            if total_wickets >= 10 or (target is not None and total_runs >= target):
                break

            batter = batting_team.lineup[striker_idx]
            bt_stat = bat_stats[striker_idx]
            probs = _odi_ball_probs(
                batter, bowler, phase, pitch_type, is_chase_death=(target is not None and over >= 38)
            )
            outcome = rng.choices(OUTCOMES, weights=[probs[o] for o in OUTCOMES], k=1)[0]

            if outcome == "EX":
                is_wide = rng.random() < 0.78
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
                        outcome="WD" if is_wide else "NB",
                        runs_batter=0,
                        runs_extras=1,
                        is_wicket=False,
                        total_score=total_runs,
                        total_wickets=total_wickets,
                    )
                )
                continue

            legal_in_over += 1
            total_legal_balls += 1
            bt_stat.balls += 1
            bw_stat.legal_balls += 1

            if outcome == "W":
                wicket_kind = _pick_wicket_kind(rng, bowler)
                total_wickets += 1
                bt_stat.is_out = True
                bt_stat.dismissal = (
                    "run out" if wicket_kind == "run out" else f"{wicket_kind} b {bowler.name}"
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


def simulate_odi_match(
    team_a: SimTeam,
    team_b: SimTeam,
    seed: int,
    pitch_type: PitchType = PitchType.FLAT,
) -> MatchResult:
    """Simulate a 50-over ODI match deterministically using `seed`."""
    rng = random.Random(seed)
    first_bat, second_bat = (team_a, team_b) if rng.random() < 0.5 else (team_b, team_a)

    inn1, events1 = _simulate_odi_innings(rng, 1, first_bat, second_bat, pitch_type)
    inn2, events2 = _simulate_odi_innings(
        rng, 2, second_bat, first_bat, pitch_type, target=inn1.runs + 1
    )

    if inn2.runs > inn1.runs:
        winner_id, winner_name = second_bat.team_id, second_bat.name
        summary = f"{second_bat.name} won by {10 - inn2.wickets} wickets"
    elif inn1.runs > inn2.runs:
        winner_id, winner_name = first_bat.team_id, first_bat.name
        summary = f"{first_bat.name} won by {inn1.runs - inn2.runs} runs"
    else:
        winner_id, winner_name, summary = None, None, "Match tied"

    return MatchResult(
        seed=seed,
        pitch_type=pitch_type,
        innings=[inn1, inn2],
        ball_log=events1 + events2,
        winner_team_id=winner_id,
        winner_team_name=winner_name,
        result_summary=summary,
    )
