from dataclasses import dataclass, field
from enum import Enum


class PitchType(str, Enum):
    FLAT = "flat"
    SEAMING = "seaming"
    TURNING = "turning"


@dataclass(frozen=True)
class SimPlayer:
    player_id: str
    name: str
    primary_role: str
    bowling_type: str = "none"  # "pace" | "spin" | "none"

    # Batting (0-99)
    bat_power: int = 50
    bat_tempo: int = 50
    bat_consistency: int = 50
    bat_anchor: int = 50
    bat_vs_pace: int = 50
    bat_vs_spin: int = 50
    bat_clutch: int = 50

    # Bowling (0-99)
    bowl_wicket_taking: int = 50
    bowl_control: int = 50
    bowl_powerplay: int = 50
    bowl_death: int = 50
    bowl_stamina: int = 50

    # Other (0-99)
    fielding: int = 50
    keeping: int = 0
    form: int = 50


@dataclass(frozen=True)
class SimTeam:
    team_id: str
    name: str
    lineup: list[SimPlayer]  # 11 players in batting order
    bowler_indices: list[int] | None = None  # optional indices into lineup (defaults to >=5 bowlers)


@dataclass
class BatterInningsStats:
    player_id: str
    name: str
    runs: int = 0
    balls: int = 0
    fours: int = 0
    sixes: int = 0
    is_out: bool = False
    dismissal: str | None = None

    @property
    def strike_rate(self) -> float:
        return round((self.runs / self.balls) * 100.0, 2) if self.balls > 0 else 0.0


@dataclass
class BowlerInningsStats:
    player_id: str
    name: str
    legal_balls: int = 0
    runs_conceded: int = 0
    wickets: int = 0
    wides: int = 0
    noballs: int = 0

    @property
    def overs_str(self) -> str:
        return f"{self.legal_balls // 6}.{self.legal_balls % 6}"

    @property
    def economy(self) -> float:
        return round((self.runs_conceded / self.legal_balls) * 6.0, 2) if self.legal_balls > 0 else 0.0


@dataclass
class BallEvent:
    innings: int
    over: int
    ball_in_over: int
    phase: str
    batter_id: str
    batter_name: str
    bowler_id: str
    bowler_name: str
    outcome: str  # "0", "1", "2", "3", "4", "6", "W", "WD", "NB"
    runs_batter: int
    runs_extras: int
    is_wicket: bool
    wicket_kind: str | None = None
    total_score: int = 0
    total_wickets: int = 0


@dataclass
class InningsScorecard:
    batting_team_id: str
    batting_team_name: str
    bowling_team_id: str
    bowling_team_name: str
    runs: int
    wickets: int
    legal_balls: int
    extras: int
    batters: list[BatterInningsStats] = field(default_factory=list)
    bowlers: list[BowlerInningsStats] = field(default_factory=list)

    @property
    def overs_str(self) -> str:
        return f"{self.legal_balls // 6}.{self.legal_balls % 6}"


@dataclass
class MatchResult:
    seed: int
    pitch_type: PitchType
    innings: list[InningsScorecard]
    ball_log: list[BallEvent]
    winner_team_id: str | None
    winner_team_name: str | None
    result_summary: str
