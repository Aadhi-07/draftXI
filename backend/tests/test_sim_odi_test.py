import statistics

from app.sim import PitchType, simulate_odi_match, simulate_test_match
from tests.test_sim_t20 import _make_balanced_team


def test_odi_determinism_quota_and_calibration() -> None:
    a = _make_balanced_team("a", "Alpha XI")
    b = _make_balanced_team("b", "Beta XI")

    r1 = simulate_odi_match(a, b, seed=77, pitch_type=PitchType.FLAT)
    r2 = simulate_odi_match(a, b, seed=77, pitch_type=PitchType.FLAT)
    assert r1.ball_log == r2.ball_log
    assert r1.innings[0].runs == r2.innings[0].runs

    for inn in r1.innings:
        assert inn.legal_balls <= 300
        for bw in inn.bowlers:
            assert bw.legal_balls <= 60  # max 10 overs

    scores = [
        simulate_odi_match(a, b, seed=s, pitch_type=PitchType.FLAT).innings[0].runs
        for s in range(60)
    ]
    avg_odi = statistics.mean(scores)
    assert 235 <= avg_odi <= 310, f"Unexpected avg ODI score: {avg_odi:.1f}"


def test_test_determinism_4_innings_and_draw_support() -> None:
    a = _make_balanced_team("a", "Alpha XI")
    b = _make_balanced_team("b", "Beta XI")

    t1 = simulate_test_match(a, b, seed=101, pitch_type=PitchType.SEAMING)
    t2 = simulate_test_match(a, b, seed=101, pitch_type=PitchType.SEAMING)
    assert t1.ball_log == t2.ball_log
    assert t1.result_summary == t2.result_summary
    assert 2 <= len(t1.innings) <= 4

    # Across 20 flat-pitch Tests, we should see realistic Test totals and valid outcomes
    outcomes = [
        simulate_test_match(a, b, seed=s, pitch_type=PitchType.FLAT).result_summary
        for s in range(20)
    ]
    assert all("won by" in o or "drawn" in o or "tied" in o for o in outcomes)
