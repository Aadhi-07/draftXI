from collections import Counter
from dataclasses import dataclass, field


class DraftRuleError(ValueError):
    """Raised when a draft action violates draft state or squad rules."""


@dataclass(frozen=True)
class DraftCandidate:
    player_id: str
    name: str
    primary_role: str
    primary_overall: int


@dataclass
class SnakeDraftState:
    team_ids: list[str]  # ordered by draft_position (0..N-1)
    squad_size: int
    role_minimums: dict[str, int]
    status: str = "ACTIVE"  # ACTIVE | PAUSED | COMPLETED
    current_pick_number: int = 1
    picked_player_ids: set[str] = field(default_factory=set)
    team_rosters: dict[str, list[DraftCandidate]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.team_ids) < 2:
            raise DraftRuleError("At least 2 teams are required for a draft.")
        for tid in self.team_ids:
            self.team_rosters.setdefault(tid, [])

    @property
    def num_teams(self) -> int:
        return len(self.team_ids)

    @property
    def total_picks(self) -> int:
        return self.num_teams * self.squad_size

    @property
    def current_round(self) -> int:
        return ((self.current_pick_number - 1) // self.num_teams) + 1

    def team_for_pick(self, pick_number: int) -> str:
        """Return the team_id on the clock for a 1-indexed pick_number in a snake draft."""
        if pick_number < 1 or pick_number > self.total_picks:
            raise DraftRuleError(f"Pick number {pick_number} out of range.")
        round_idx = (pick_number - 1) // self.num_teams
        pos_in_round = (pick_number - 1) % self.num_teams
        if round_idx % 2 == 0:
            team_idx = pos_in_round
        else:
            team_idx = self.num_teams - 1 - pos_in_round
        return self.team_ids[team_idx]

    @property
    def current_team_id(self) -> str | None:
        if self.status == "COMPLETED" or self.current_pick_number > self.total_picks:
            return None
        return self.team_for_pick(self.current_pick_number)

    def unmet_role_minimums(self, team_id: str) -> dict[str, int]:
        counts = Counter(p.primary_role for p in self.team_rosters.get(team_id, []))
        return {
            role: max(0, req - counts.get(role, 0))
            for role, req in self.role_minimums.items()
            if req - counts.get(role, 0) > 0
        }

    def can_team_pick_role(self, team_id: str, role: str) -> bool:
        """Ensure picking `role` does not make remaining role minimums unreachable."""
        roster = self.team_rosters[team_id]
        if len(roster) >= self.squad_size:
            return False

        counts = Counter(p.primary_role for p in roster)
        counts[role] += 1
        remaining_slots = self.squad_size - (len(roster) + 1)
        unmet_after = sum(
            max(0, req - counts.get(r, 0)) for r, req in self.role_minimums.items()
        )
        return unmet_after <= remaining_slots

    def make_pick(self, team_id: str, candidate: DraftCandidate) -> tuple[int, int]:
        """Validate and apply a pick, returning (pick_number, round_number)."""
        if self.status != "ACTIVE":
            raise DraftRuleError(f"Cannot pick when draft is {self.status}.")
        expected_team = self.current_team_id
        if expected_team is None:
            raise DraftRuleError("Draft is already completed.")
        if team_id != expected_team:
            raise DraftRuleError("It is not this team's turn to pick.")
        if candidate.player_id in self.picked_player_ids:
            raise DraftRuleError("Player has already been drafted.")
        if not self.can_team_pick_role(team_id, candidate.primary_role):
            unmet = self.unmet_role_minimums(team_id)
            raise DraftRuleError(
                f"Pick violates squad role minimums; must draft from {list(unmet.keys())}."
            )

        pick_num = self.current_pick_number
        round_num = self.current_round
        self.picked_player_ids.add(candidate.player_id)
        self.team_rosters[team_id].append(candidate)

        if self.current_pick_number >= self.total_picks:
            self.current_pick_number = self.total_picks + 1
            self.status = "COMPLETED"
        else:
            self.current_pick_number += 1

        return pick_num, round_num

    def choose_auto_pick(self, available: list[DraftCandidate]) -> DraftCandidate:
        """Choose the highest-rated available player that satisfies role minimums."""
        team_id = self.current_team_id
        if team_id is None:
            raise DraftRuleError("Draft is already completed.")
        for cand in sorted(available, key=lambda c: c.primary_overall, reverse=True):
            if cand.player_id in self.picked_player_ids:
                continue
            if self.can_team_pick_role(team_id, cand.primary_role):
                return cand
        raise DraftRuleError("No eligible player available for auto-pick.")

    def pause(self) -> None:
        if self.status != "ACTIVE":
            raise DraftRuleError("Draft is not active.")
        self.status = "PAUSED"

    def resume(self) -> None:
        if self.status != "PAUSED":
            raise DraftRuleError("Draft is not paused.")
        self.status = "ACTIVE"
