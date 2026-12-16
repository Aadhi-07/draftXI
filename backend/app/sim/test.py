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

TEST_MAX_OVERS = 450  # 5 days x 90 overs/day

TEST_BASELINES: dict[str, float] = {
    "0": 0.675,
    "1": 0.195,
    "2": 0.032,
    "3": 0.008,
    "4": 0.056,
    "6": 0.006,
    "W": 0.017,
    "EX": 0.011,
}


def _test_ball_probs(
    batter: SimPlayer,
    bowler: SimPlayer,
    pitch_type: PitchType,
    wear_factor: float,
    bowler_overs_in_inn: int,
) -> dict[str, float]:
    base = dict(TEST_BASELINES)
    vs_type = batter.bat_vs_spin if bowler.bowling_type == "spin" else batter.bat_vs_pace

    bat_attack = (
        0.35 * _norm(batter.bat_tempo)
        + 0.25 * _norm(batter.bat_power)
        + 0.25 * _norm(vs_type)
        + 0.15 * _norm(batter.form)
    )
    bat_survival = (
        0.45 * _norm(batter.bat_consistency)
        + 0.40 * _norm(batter.bat_anchor)
        + 0.15 * _norm(vs_type)
    )

    # Stamina fatigue: high-stamina bowlers resist fatigue in long spells/innings
    fatigue = max(0.0, (bowler_overs_in_inn - 12) * 0.015 * (1.2 - 0.5 * _norm(bowler.bowl_stamina)))
    bowl_threat = 0.70 * _norm(bowler.bowl_wicket_taking) + 0.30 * _norm(bowler.bowl_stamina) - fatigue
    bowl_tightness = 0.70 * _norm(bowler.bowl_control) + 0.30 * _norm(bowler.bowl_stamina) - fatigue

    scoring_edge = bat_attack - 0.85 * bowl_tightness
    wicket_edge = bowl_threat - 0.80 * bat_survival

    pitch_scoring = 1.0 - 0.20 * wear_factor
    pitch_wicket = 1.0 + 0.35 * wear_factor
    if pitch_type == PitchType.FLAT:
        pitch_scoring *= 1.08
        pitch_wicket *= 0.88
    elif pitch_type == PitchType.SEAMING:
        pitch_scoring *= 0.92
        pitch_wicket *= 1.18 if bowler.bowling_type == "pace" else 1.00
    elif pitch_type == PitchType.TURNING:
        pitch_scoring *= 0.91
        pitch_wicket *= (1.22 + 0.25 * wear_factor) if bowler.bowling_type == "spin" else 1.00

    p = {
        "0": base["0"] * max(0.65, 1.0 - 0.15 * scoring_edge),
        "1": base["1"] * max(0.65, 1.0 + 0.12 * scoring_edge),
        "2": base["2"] * max(0.60, 1.0 + 0.12 * scoring_edge),
        "3": base["3"] * max(0.50, 1.0 + 0.10 * scoring_edge),
        "4": base["4"] * max(0.45, (1.0 + 0.25 * scoring_edge) * pitch_scoring),
        "6": base["6"] * max(0.35, (1.0 + 0.30 * _norm(batter.bat_power)) * pitch_scoring),
        "W": base["W"] * max(0.40, (1.0 + 0.35 * wicket_edge) * pitch_wicket),
        "EX": base["EX"] * max(0.50, 1.0 - 0.25 * _norm(bowler.bowl_control)),
    }
    total = sum(p.values())
    return {k: v / total for k, v in p.items()}


def _simulate_test_innings(
    rng: random.Random,
    innings_num: int,
    batting_team: SimTeam,
    bowling_team: SimTeam,
    pitch_type: PitchType,
    match_overs_used: int,
    declare_target: int | None = None,
    chase_target: int | None = None,
) -> tuple[InningsScorecard, list[BallEvent], int]:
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

    while match_overs_used < TEST_MAX_OVERS:
        if total_wickets >= 10:
            break
        if chase_target is not None and total_runs >= chase_target:
            break
        if declare_target is not None and total_runs >= declare_target:
            break

        over_num = total_legal_balls // 6
        day = min(5, (match_overs_used // 90) + 1)
        wear_factor = min(0.45, match_overs_used / TEST_MAX_OVERS * 0.45)
        phase = f"day{day}"

        eligible = [idx for idx in bowler_pool if idx != last_bowler_idx] or bowler_pool
        weights = [
            max(
                1.0,
                bowling_team.lineup[idx].bowl_wicket_taking
                + 0.4 * bowling_team.lineup[idx].bowl_stamina
                - overs_bowled[idx] * 0.8,
            )
            for idx in eligible
        ]
        bowler_idx = rng.choices(eligible, weights=weights, k=1)[0]
        bowler = bowling_team.lineup[bowler_idx]
        bw_stat = bowl_stats[bowler_idx]

        legal_in_over = 0
        while legal_in_over < 6:
            if total_wickets >= 10 or (chase_target is not None and total_runs >= chase_target):
                break

            batter = batting_team.lineup[striker_idx]
            bt_stat = bat_stats[striker_idx]
            probs = _test_ball_probs(
                batter, bowler, pitch_type, wear_factor, overs_bowled[bowler_idx]
            )
            outcome = rng.choices(OUTCOMES, weights=[probs[o] for o in OUTCOMES], k=1)[0]

            if outcome == "EX":
                is_wide = rng.random() < 0.45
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
                        over=over_num,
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
                        over=over_num,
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
                        over=over_num,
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
            match_overs_used += 1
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
    return scorecard, events, match_overs_used


def simulate_test_match(
    team_a: SimTeam,
    team_b: SimTeam,
    seed: int,
    pitch_type: PitchType = PitchType.SEAMING,
) -> MatchResult:
    """Simulate a 5-day, 4-innings Test match deterministically using `seed`."""
    rng = random.Random(seed)
    first_bat, second_bat = (team_a, team_b) if rng.random() < 0.5 else (team_b, team_a)

    innings_list: list[InningsScorecard] = []
    all_events: list[BallEvent] = []
    overs_used = 0

    # Innings 1 (declare if >= 500)
    inn1, ev1, overs_used = _simulate_test_innings(
        rng, 1, first_bat, second_bat, pitch_type, overs_used, declare_target=500
    )
    innings_list.append(inn1)
    all_events.extend(ev1)

    # Innings 2
    if overs_used < TEST_MAX_OVERS:
        inn2, ev2, overs_used = _simulate_test_innings(
            rng, 2, second_bat, first_bat, pitch_type, overs_used, declare_target=inn1.runs + 250
        )
        innings_list.append(inn2)
        all_events.extend(ev2)

    # Innings 3 (declare once lead >= 330)
    if overs_used < TEST_MAX_OVERS and len(innings_list) == 2:
        lead_before_3 = innings_list[0].runs - innings_list[1].runs
        declare_3 = max(50, 330 - lead_before_3)
        inn3, ev3, overs_used = _simulate_test_innings(
            rng, 3, first_bat, second_bat, pitch_type, overs_used, declare_target=declare_3
        )
        innings_list.append(inn3)
        all_events.extend(ev3)

    # Innings 4
    winner_id: str | None = None
    winner_name: str | None = None
    summary = "Match drawn"

    if overs_used < TEST_MAX_OVERS and len(innings_list) == 3:
        target = (innings_list[0].runs + innings_list[2].runs) - innings_list[1].runs + 1
        if target <= 0:
            # First team already lost by an innings if inn2 > inn1+inn3, though rare
            winner_id, winner_name = second_bat.team_id, second_bat.name
            summary = f"{second_bat.name} won by an innings and {abs(target) + 1} runs"
        else:
            inn4, ev4, overs_used = _simulate_test_innings(
                rng, 4, second_bat, first_bat, pitch_type, overs_used, chase_target=target
            )
            innings_list.append(inn4)
            all_events.extend(ev4)

            if inn4.runs >= target:
                winner_id, winner_name = second_bat.team_id, second_bat.name
                summary = f"{second_bat.name} won by {10 - inn4.wickets} wickets"
            elif inn4.wickets >= 10:
                margin = target - 1 - inn4.runs
                if margin == 0:
                    summary = "Match tied"
                else:
                    winner_id, winner_name = first_bat.team_id, first_bat.name
                    summary = f"{first_bat.name} won by {margin} runs"
            else:
                summary = "Match drawn"

    return MatchResult(
        seed=seed,
        pitch_type=pitch_type,
        innings=innings_list,
        ball_log=all_events,
        winner_team_id=winner_id,
        winner_team_name=winner_name,
        result_summary=summary,
    )
