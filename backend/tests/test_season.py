import uuid
from datetime import UTC, datetime

from app.models.league import LeagueTeam
from app.models.season import Fixture, FixtureStage, FixtureStatus
from app.services.season_service import compute_standings, generate_round_robin_pairings


def test_round_robin_pairings_even_and_odd() -> None:
    ids4 = [uuid.uuid4() for _ in range(4)]
    p4 = generate_round_robin_pairings(ids4)
    assert len(p4) == 6  # 4 * 3 / 2
    pairs4 = {frozenset((h, a)) for _, h, a in p4}
    assert len(pairs4) == 6

    ids5 = [uuid.uuid4() for _ in range(5)]
    p5 = generate_round_robin_pairings(ids5)
    assert len(p5) == 10  # 5 * 4 / 2
    pairs5 = {frozenset((h, a)) for _, h, a in p5}
    assert len(pairs5) == 10


def test_standings_points_and_nrr() -> None:
    t1_id, t2_id = uuid.uuid4(), uuid.uuid4()
    t1 = LeagueTeam(id=t1_id, league_id=uuid.uuid4(), user_id=uuid.uuid4(), team_name="Team A")
    t2 = LeagueTeam(id=t2_id, league_id=uuid.uuid4(), user_id=uuid.uuid4(), team_name="Team B")

    fx = Fixture(
        id=uuid.uuid4(),
        season_id=uuid.uuid4(),
        round_number=1,
        stage=FixtureStage.LEAGUE,
        home_team_id=t1_id,
        away_team_id=t2_id,
        pitch_type="flat",
        scheduled_at=datetime.now(UTC),
        status=FixtureStatus.COMPLETED,
        seed=1,
        winner_team_id=t1_id,
        scorecard={
            "innings": [
                {
                    "batting_team_id": str(t1_id),
                    "bowling_team_id": str(t2_id),
                    "runs": 180,
                    "wickets": 5,
                    "legal_balls": 120,
                },
                {
                    "batting_team_id": str(t2_id),
                    "bowling_team_id": str(t1_id),
                    "runs": 150,
                    "wickets": 10,
                    "legal_balls": 110,  # all out -> counts as 120 balls for NRR
                },
            ]
        },
    )

    table = compute_standings([t1, t2], [fx])
    assert table[0]["team_id"] == str(t1_id)
    assert table[0]["points"] == 2
    assert table[0]["nrr"] == 1.5  # 9.0 RPO - 7.5 RPO
    assert table[1]["team_id"] == str(t2_id)
    assert table[1]["points"] == 0
    assert table[1]["nrr"] == -1.5
