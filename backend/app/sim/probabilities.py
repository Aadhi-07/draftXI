from app.sim.models import PitchType, SimPlayer

OUTCOMES = ("0", "1", "2", "3", "4", "6", "W", "EX")

# Phase baseline probabilities for an average (50-rated) T20 matchup.
# Calibrated to yield ~155-165 average 1st-innings T20 score and ~130-135 SR.
PHASE_BASELINES: dict[str, dict[str, float]] = {
    "powerplay": {
        "0": 0.360,
        "1": 0.320,
        "2": 0.065,
        "3": 0.008,
        "4": 0.125,
        "6": 0.045,
        "W": 0.042,
        "EX": 0.035,
    },
    "middle": {
        "0": 0.310,
        "1": 0.400,
        "2": 0.080,
        "3": 0.010,
        "4": 0.085,
        "6": 0.042,
        "W": 0.043,
        "EX": 0.030,
    },
    "death": {
        "0": 0.250,
        "1": 0.340,
        "2": 0.095,
        "3": 0.012,
        "4": 0.120,
        "6": 0.080,
        "W": 0.068,
        "EX": 0.035,
    },
}


def _norm(rating: int) -> float:
    """Normalize a 0-99 attribute around 50 into [-1.0, +1.0]."""
    return (max(0, min(99, rating)) - 50.0) / 50.0


def compute_ball_probabilities(
    batter: SimPlayer,
    bowler: SimPlayer,
    phase: str,
    pitch_type: PitchType,
    is_chase_death: bool = False,
) -> dict[str, float]:
    """Compute normalized outcome probabilities for a single delivery."""
    base = dict(PHASE_BASELINES[phase])

    # Batter vs bowler matchup
    vs_type = batter.bat_vs_spin if bowler.bowling_type == "spin" else batter.bat_vs_pace
    bat_form = _norm(batter.form) * 0.10
    bowl_form = _norm(bowler.form) * 0.10

    bat_attack = (
        0.40 * _norm(batter.bat_tempo)
        + 0.35 * _norm(batter.bat_power)
        + 0.25 * _norm(vs_type)
        + bat_form
    )
    if is_chase_death:
        bat_attack += 0.20 * _norm(batter.bat_clutch)

    bat_survival = (
        0.55 * _norm(batter.bat_consistency)
        + 0.30 * _norm(batter.bat_anchor)
        + 0.15 * _norm(vs_type)
        + 0.5 * bat_form
    )

    bowl_phase_attr = (
        bowler.bowl_powerplay
        if phase == "powerplay"
        else bowler.bowl_death
        if phase == "death"
        else bowler.bowl_control
    )
    bowl_threat = 0.65 * _norm(bowler.bowl_wicket_taking) + 0.35 * _norm(bowl_phase_attr) + bowl_form
    bowl_tightness = 0.65 * _norm(bowler.bowl_control) + 0.35 * _norm(bowl_phase_attr) + bowl_form

    # Net edges
    scoring_edge = bat_attack - 0.85 * bowl_tightness
    wicket_edge = bowl_threat - 0.80 * bat_survival

    # Pitch adjustments
    pitch_scoring = 1.0
    pitch_wicket = 1.0
    if pitch_type == PitchType.FLAT:
        pitch_scoring = 1.12
        pitch_wicket = 0.86
    elif pitch_type == PitchType.SEAMING:
        pitch_scoring = 0.92
        pitch_wicket = 1.18 if bowler.bowling_type == "pace" else 1.00
    elif pitch_type == PitchType.TURNING:
        pitch_scoring = 0.91
        pitch_wicket = 1.20 if bowler.bowling_type == "spin" else 1.00

    # Apply multiplicative adjustments
    p = {
        "0": base["0"] * max(0.55, 1.0 - 0.22 * scoring_edge),
        "1": base["1"] * max(0.65, 1.0 + 0.08 * bat_survival - 0.06 * bowl_tightness),
        "2": base["2"] * max(0.60, 1.0 + 0.12 * scoring_edge),
        "3": base["3"] * max(0.50, 1.0 + 0.10 * scoring_edge),
        "4": base["4"] * max(0.45, (1.0 + 0.30 * scoring_edge) * pitch_scoring),
        "6": base["6"] * max(0.35, (1.0 + 0.38 * (_norm(batter.bat_power) - 0.7 * bowl_tightness)) * pitch_scoring),
        "W": base["W"] * max(0.40, (1.0 + 0.35 * wicket_edge) * pitch_wicket),
        "EX": base["EX"] * max(0.50, 1.0 - 0.25 * _norm(bowler.bowl_control)),
    }

    total = sum(p.values())
    return {k: v / total for k, v in p.items()}
