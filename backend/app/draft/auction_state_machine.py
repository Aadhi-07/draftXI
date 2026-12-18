from collections import Counter
from dataclasses import dataclass, field

from app.draft.auction_roles import bid_increment_for
from app.draft.state_machine import DraftCandidate, DraftRuleError


@dataclass
class AuctionDraftState:
    team_ids: list[str]
    squad_size: int
    role_minimums: dict[str, int]
    role_maximums: dict[str, int] = field(default_factory=dict)
    min_squad: int | None = None
    budget: int = 150
    min_bid: int = 2
    min_increment: int = 1
    use_dynamic_increments: bool = True
    status: str = "ACTIVE"  # ACTIVE | PAUSED | COMPLETED
    nominator_idx: int = 0
    nominated_player: DraftCandidate | None = None
    current_bid: int = 0
    highest_bidder_team_id: str | None = None
    picked_player_ids: set[str] = field(default_factory=set)
    unsold_player_ids: set[str] = field(default_factory=set)
    done_team_ids: set[str] = field(default_factory=set)
    team_rosters: dict[str, list[DraftCandidate]] = field(default_factory=dict)
    team_budgets: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.team_ids) < 2:
            raise DraftRuleError("At least 2 teams are required for an auction.")
        if self.min_squad is None:
            self.min_squad = min(self.squad_size, sum(self.role_minimums.values()) or self.squad_size)
        for tid in self.team_ids:
            self.team_rosters.setdefault(tid, [])
            self.team_budgets.setdefault(tid, self.budget)

    @property
    def current_nominator_team_id(self) -> str | None:
        if self.status == "COMPLETED":
            return None
        return self.team_ids[self.nominator_idx]

    def unmet_role_minimums(self, team_id: str) -> dict[str, int]:
        counts = Counter(p.primary_role for p in self.team_rosters[team_id])
        return {
            r: max(0, req - counts.get(r, 0))
            for r, req in self.role_minimums.items()
            if req > counts.get(r, 0)
        }

    def can_team_mark_done(self, team_id: str) -> bool:
        roster = self.team_rosters[team_id]
        min_sq = self.min_squad if self.min_squad is not None else self.squad_size
        return len(roster) >= min_sq and sum(self.unmet_role_minimums(team_id).values()) == 0

    def max_bid_for_team(self, team_id: str) -> int:
        roster = self.team_rosters[team_id]
        if len(roster) >= self.squad_size or team_id in self.done_team_ids:
            return 0
        min_sq = self.min_squad if self.min_squad is not None else self.squad_size
        slots_to_min = max(0, min_sq - (len(roster) + 1))

        counts = Counter(p.primary_role for p in roster)
        if self.nominated_player is not None:
            counts[self.nominated_player.primary_role] += 1
        unmet_after = sum(
            max(0, req - counts.get(r, 0)) for r, req in self.role_minimums.items()
        )
        required_future = max(slots_to_min, unmet_after)
        return max(0, self.team_budgets[team_id] - required_future * self.min_bid)

    def can_team_pick_role(self, team_id: str, role: str) -> bool:
        roster = self.team_rosters[team_id]
        if len(roster) >= self.squad_size or team_id in self.done_team_ids:
            return False
        counts = Counter(p.primary_role for p in roster)
        if role in self.role_maximums and counts.get(role, 0) >= int(self.role_maximums[role]):
            return False
        counts[role] += 1
        remaining_slots = self.squad_size - (len(roster) + 1)
        unmet_after = sum(
            max(0, req - counts.get(r, 0)) for r, req in self.role_minimums.items()
        )
        return unmet_after <= remaining_slots

    def next_min_bid(self) -> int:
        if self.highest_bidder_team_id is None:
            return self.current_bid
        step = (
            bid_increment_for(self.current_bid, purse=self.budget)
            if self.use_dynamic_increments
            else self.min_increment
        )
        return self.current_bid + max(self.min_increment, step)

    def is_team_eligible_for_lot(self, team_id: str) -> bool:
        if self.status != "ACTIVE" or self.nominated_player is None:
            return False
        if team_id in self.done_team_ids:
            return False
        if len(self.team_rosters[team_id]) >= self.squad_size:
            return False
        if not self.can_team_pick_role(team_id, self.nominated_player.primary_role):
            return False
        return self.max_bid_for_team(team_id) >= self.next_min_bid()

    def ineligible_team_ids(self) -> set[str]:
        if self.nominated_player is None:
            return set()
        return {
            tid
            for tid in self.team_ids
            if tid != self.highest_bidder_team_id and not self.is_team_eligible_for_lot(tid)
        }

    def nominate(self, team_id: str, candidate: DraftCandidate, opening_bid: int | None = None) -> None:
        if self.status != "ACTIVE":
            raise DraftRuleError(f"Cannot nominate when auction is {self.status}.")
        if self.nominated_player is not None:
            raise DraftRuleError("A player is already on the block.")
        if team_id != self.current_nominator_team_id:
            raise DraftRuleError("It is not this team's turn to nominate.")
        if candidate.player_id in self.picked_player_ids:
            raise DraftRuleError("Player has already been drafted.")

        bid = self.min_bid if opening_bid is None else opening_bid
        if bid < self.min_bid:
            raise DraftRuleError(f"Opening bid must be at least {self.min_bid}.")
        if bid > self.max_bid_for_team(team_id):
            raise DraftRuleError("Opening bid exceeds your max allowable bid.")
        if not self.can_team_pick_role(team_id, candidate.primary_role):
            raise DraftRuleError("Nomination violates your squad role minimums.")

        self.nominated_player = candidate
        self.current_bid = bid
        self.highest_bidder_team_id = team_id

    def server_nominate(
        self, candidate: DraftCandidate, base_price: int | None = None
    ) -> None:
        """Server-driven nomination: put candidate on the block at base price with no leader."""
        if self.status != "ACTIVE":
            raise DraftRuleError(f"Cannot nominate when auction is {self.status}.")
        if self.nominated_player is not None:
            raise DraftRuleError("A player is already on the block.")
        if candidate.player_id in self.picked_player_ids:
            raise DraftRuleError("Player has already been drafted.")
        self.nominated_player = candidate
        self.current_bid = self.min_bid if base_price is None else max(1, base_price)
        self.highest_bidder_team_id = None

    def place_bid(self, team_id: str, amount: int) -> None:
        if self.status != "ACTIVE":
            raise DraftRuleError(f"Cannot bid when auction is {self.status}.")
        if self.nominated_player is None:
            raise DraftRuleError("No player is currently on the block.")
        if team_id == self.highest_bidder_team_id:
            raise DraftRuleError("You already hold the highest bid.")
        min_required = self.next_min_bid()
        if amount < min_required:
            raise DraftRuleError(f"Bid must be at least {min_required}.")
        if amount > self.max_bid_for_team(team_id):
            raise DraftRuleError("Bid exceeds your max allowable bid to complete your squad.")
        if not self.can_team_pick_role(team_id, self.nominated_player.primary_role):
            raise DraftRuleError("Winning this player would violate your squad role minimums.")

        self.current_bid = amount
        self.highest_bidder_team_id = team_id

    def mark_unsold(self) -> DraftCandidate:
        if self.nominated_player is None:
            raise DraftRuleError("No active lot to mark unsold.")
        player = self.nominated_player
        self.unsold_player_ids.add(player.player_id)
        self.nominated_player = None
        self.current_bid = 0
        self.highest_bidder_team_id = None
        return player

    def close_lot(self) -> tuple[str, DraftCandidate, int]:
        if self.nominated_player is None or self.highest_bidder_team_id is None:
            raise DraftRuleError("No active lot to close.")

        winner_id = self.highest_bidder_team_id
        player = self.nominated_player
        price = self.current_bid

        self.picked_player_ids.add(player.player_id)
        self.team_rosters[winner_id].append(player)
        self.team_budgets[winner_id] -= price

        self.nominated_player = None
        self.current_bid = 0
        self.highest_bidder_team_id = None

        if all(
            len(self.team_rosters[tid]) >= self.squad_size or tid in self.done_team_ids
            for tid in self.team_ids
        ):
            self.status = "COMPLETED"
        else:
            for offset in range(1, len(self.team_ids) + 1):
                nxt = (self.nominator_idx + offset) % len(self.team_ids)
                if len(self.team_rosters[self.team_ids[nxt]]) < self.squad_size:
                    self.nominator_idx = nxt
                    break

        return winner_id, player, price
