import statistics

from app.sim import PitchType, SimPlayer, SimTeam, simulate_t20_match


def _make_balanced_team(team_id: str, name: str, boost: int = 0) -> SimTeam:
    def clamp(val: int) -> int:
        return max(10, min(95, val))

    lineup = [
        SimPlayer(
            player_id=f"{team_id}_p{i}",
            name=f"{name} Player {i}",
            primary_role="opener" if i < 2 else "middle_order" if i < 5 else "all_rounder" if i < 7 else "pace" if i < 9 else "spin",
            bowling_type="none" if i < 5 else "pace" if i < 9 else "spin",
            bat_power=clamp(62 + boost - i * 3),
            bat_tempo=clamp(62 + boost - i * 3),
            bat_consistency=clamp(60 + boost - i * 2),
            bat_anchor=clamp(55 + boost - i * 2),
            bat_vs_pace=clamp(58 + boost - i * 2),
            bat_vs_spin=clamp(58 + boost - i * 2),
            bat_clutch=clamp(58 + boost - i * 2),
            bowl_wicket_taking=clamp(30 + boost if i < 5 else 58 + boost),
            bowl_control=clamp(30 + boost if i < 5 else 58 + boost),
            bowl_powerplay=clamp(30 + boost if i < 5 else 56 + boost),
            bowl_death=clamp(30 + boost if i < 5 else 56 + boost),
            form=clamp(52 + boost),
        )
        for i in range(11)
    ]
    return SimTeam(team_id=team_id, name=name, lineup=lineup)


def test_seeded_determinism() -> None:
    team_a = _make_balanced_team("a", "Alpha XI")
    team_b = _make_balanced_team("b", "Beta XI")

    res1 = simulate_t20_match(team_a, team_b, seed=42, pitch_type=PitchType.FLAT)
    res2 = simulate_t20_match(team_a, team_b, seed=42, pitch_type=PitchType.FLAT)
    res3 = simulate_t20_match(team_a, team_b, seed=99, pitch_type=PitchType.FLAT)

    assert res1.innings[0].runs == res2.innings[0].runs
    assert res1.innings[1].runs == res2.innings[1].runs
    assert res1.ball_log == res2.ball_log
    assert res1.result_summary == res2.result_summary

    # Different seed should produce a different ball sequence
    assert res1.ball_log != res3.ball_log


def test_bowler_quota_and_no_consecutive_overs() -> None:
    team_a = _make_balanced_team("a", "Alpha XI")
    team_b = _make_balanced_team("b", "Beta XI")
    res = simulate_t20_match(team_a, team_b, seed=12345, pitch_type=PitchType.SEAMING)

    for inn in res.innings:
        assert inn.legal_balls <= 120
        assert inn.wickets <= 10
        for bowler in inn.bowlers:
            assert bowler.legal_balls <= 24  # max 4 overs

    for inn_num in (1, 2):
        inn_events = [e for e in res.ball_log if e.innings == inn_num]
        overs_bowlers = []
        seen_overs = set()
        for e in inn_events:
            if e.over not in seen_overs:
                seen_overs.add(e.over)
                overs_bowlers.append(e.bowler_id)
        for i in range(1, len(overs_bowlers)):
            assert overs_bowlers[i] != overs_bowlers[i - 1]


def test_t20_score_and_strike_rate_calibration() -> None:
    team_a = _make_balanced_team("a", "Alpha XI")
    team_b = _make_balanced_team("b", "Beta XI")

    first_inn_scores = []
    total_runs = 0
    total_balls = 0

    for seed in range(200):
        res = simulate_t20_match(team_a, team_b, seed=seed, pitch_type=PitchType.SEAMING)
        first_inn_scores.append(res.innings[0].runs)
        for inn in res.innings:
            for bat in inn.batters:
                total_runs += bat.runs
                total_balls += bat.balls

    avg_score = statistics.mean(first_inn_scores)
    avg_sr = (total_runs / total_balls) * 100.0

    assert 148 <= avg_score <= 172, f"Unexpected avg T20 score: {avg_score:.2f}"
    assert 118 <= avg_sr <= 145, f"Unexpected avg T20 strike rate: {avg_sr:.2f}"


def test_pitch_and_rating_effects() -> None:
    strong = _make_balanced_team("s", "Strong XI", boost=18)
    weak = _make_balanced_team("w", "Weak XI", boost=-15)

    strong_wins = 0
    for seed in range(100):
        res = simulate_t20_match(strong, weak, seed=seed, pitch_type=PitchType.FLAT)
        if res.winner_team_id == "s":
            strong_wins += 1
    assert strong_wins >= 70, f"Strong team only won {strong_wins}/100"

    bal_a = _make_balanced_team("a", "Alpha XI")
    bal_b = _make_balanced_team("b", "Beta XI")
    flat_avg = statistics.mean(
        simulate_t20_match(bal_a, bal_b, seed=s, pitch_type=PitchType.FLAT).innings[0].runs
        for s in range(100)
    )
    seam_avg = statistics.mean(
        simulate_t20_match(bal_a, bal_b, seed=s, pitch_type=PitchType.SEAMING).innings[0].runs
        for s in range(100)
    )
    assert flat_avg > seam_avg
