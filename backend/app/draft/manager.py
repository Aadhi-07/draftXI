import asyncio
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, WebSocket, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import async_session_maker
from app.core.player_profiles import enrich_player_payload
from app.draft.auction_roles import (
    AUCTION_SET_ORDER,
    SET_LABELS,
    SET_TO_PRIMARY_ROLE,
    base_price_for_purse,
    bid_increment_for,
    build_league_auction_pool,
    derive_auction_role,
    load_auction_pool_config,
)
from app.draft.auction_state_machine import AuctionDraftState
from app.draft.redis_bus import RedisRoomBus
from app.draft.state_machine import DraftCandidate, DraftRuleError, SnakeDraftState
from app.models.draft import DraftChatMessage, DraftPick, DraftSession, DraftStatus
from app.models.league import League, LeagueStatus, LeagueTeam
from app.models.player import Player, PlayerExternalId, PlayerRating, RatingSnapshot
from app.models.user import User

_pool_cfg = load_auction_pool_config()
BID_TIMER_SECONDS = int(_pool_cfg.get("bid_timer_seconds", 30))
BID_RESET_MIN_SECONDS = int(_pool_cfg.get("bid_reset_min_seconds", 10))
GOING_CALL_DELAY_SECONDS = 1.0
NEXT_LOT_DELAY_SECONDS = 3.0


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


class DraftRoomManager:
    def __init__(self) -> None:
        self._connections: dict[uuid.UUID, set[WebSocket]] = {}
        self._socket_users: dict[WebSocket, uuid.UUID] = {}
        self._online_counts: dict[uuid.UUID, dict[uuid.UUID, int]] = {}
        self._ready_users: dict[uuid.UUID, set[uuid.UUID]] = {}
        self._timers: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._next_lot_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._set_break_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self.bus = RedisRoomBus()

    async def connect(
        self, league_id: uuid.UUID, ws: WebSocket, user_id: uuid.UUID | None = None
    ) -> bool:
        await ws.accept()
        self._connections.setdefault(league_id, set()).add(ws)
        became_online = False
        if user_id is not None:
            self._socket_users[ws] = user_id
            counts = self._online_counts.setdefault(league_id, {})
            prev = counts.get(user_id, 0)
            counts[user_id] = prev + 1
            became_online = prev == 0
        return became_online

    def disconnect(self, league_id: uuid.UUID, ws: WebSocket) -> uuid.UUID | None:
        conns = self._connections.get(league_id)
        if conns and ws in conns:
            conns.remove(ws)
        user_id = self._socket_users.pop(ws, None)
        if user_id is not None:
            counts = self._online_counts.get(league_id)
            if counts and user_id in counts:
                counts[user_id] -= 1
                if counts[user_id] <= 0:
                    counts.pop(user_id, None)
                    return user_id
        return None

    def get_online_user_ids(self, league_id: uuid.UUID) -> list[str]:
        return sorted(str(uid) for uid in self._online_counts.get(league_id, {}).keys())

    def get_ready_user_ids(self, league_id: uuid.UUID) -> list[str]:
        return sorted(str(uid) for uid in self._ready_users.get(league_id, set()))

    def set_user_ready(self, league_id: uuid.UUID, user_id: uuid.UUID, ready: bool) -> list[str]:
        rset = self._ready_users.setdefault(league_id, set())
        if ready:
            rset.add(user_id)
        else:
            rset.discard(user_id)
        return self.get_ready_user_ids(league_id)

    async def _local_broadcast(self, league_id: uuid.UUID, payload: dict[str, Any]) -> None:
        conns = list(self._connections.get(league_id, set()))
        dead: list[WebSocket] = []
        for ws in conns:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(league_id, ws)

    async def broadcast(self, league_id: uuid.UUID, payload: dict[str, Any]) -> None:
        published = await self.bus.publish(league_id, payload)
        if not published:
            await self._local_broadcast(league_id, payload)

    def start_bus_listener(self) -> None:
        self.bus.start_listener(self._local_broadcast)

    async def stop_bus_listener(self) -> None:
        await self.bus.stop_listener()

    def _schedule_timer(self, league_id: uuid.UUID, deadline: datetime | None) -> None:
        existing = self._timers.pop(league_id, None)
        if existing and not existing.done():
            existing.cancel()
        deadline_utc = _ensure_utc(deadline)
        if deadline_utc is None:
            return

        async def _timer_task() -> None:
            delay = max(0.05, (deadline_utc - datetime.now(UTC)).total_seconds())
            await asyncio.sleep(delay)
            await self.auto_pick_if_expired(league_id)

        self._timers[league_id] = asyncio.create_task(_timer_task())

    def _schedule_next_lot(self, league_id: uuid.UUID, delay_seconds: float) -> None:
        existing = self._next_lot_tasks.pop(league_id, None)
        if existing and not existing.done():
            existing.cancel()

        async def _next_lot_task() -> None:
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)
            await self.nominate_next_lot(league_id)

        self._next_lot_tasks[league_id] = asyncio.create_task(_next_lot_task())

    def _schedule_set_break(self, league_id: uuid.UUID, break_until: datetime | None) -> None:
        existing = self._set_break_tasks.pop(league_id, None)
        if existing and not existing.done():
            existing.cancel()
        until_utc = _ensure_utc(break_until)
        if until_utc is None:
            return

        async def _break_task() -> None:
            delay = max(0.05, (until_utc - datetime.now(UTC)).total_seconds())
            await asyncio.sleep(delay)
            await self.finish_set_break(league_id)

        self._set_break_tasks[league_id] = asyncio.create_task(_break_task())

    async def recover_active_timers(self) -> None:
        """Resume timers for all ACTIVE draft sessions from their stored DB deadlines."""
        try:
            async with async_session_maker() as db:
                active_sessions = (
                    await db.scalars(
                        select(DraftSession).where(DraftSession.status == DraftStatus.ACTIVE)
                    )
                ).all()
                for sess in active_sessions:
                    q = sess.auction_queue or {}
                    break_until_raw = q.get("set_break_until")
                    if break_until_raw:
                        self._schedule_set_break(sess.league_id, datetime.fromisoformat(break_until_raw))
                    elif sess.pick_deadline is not None:
                        self._schedule_timer(sess.league_id, sess.pick_deadline)
                    elif sess.nominated_player_id is None:
                        league = await db.scalar(select(League).where(League.id == sess.league_id))
                        if league and (league.rules or {}).get("draft_type") == "auction":
                            self._schedule_next_lot(sess.league_id, 0.1)
        except Exception:
            pass

    async def _build_state_machine(
        self, db: AsyncSession, league: League, session: DraftSession
    ) -> tuple[SnakeDraftState, list[LeagueTeam], dict[uuid.UUID, DraftCandidate]]:
        teams = sorted(
            [t for t in league.teams if not t.is_kicked],
            key=lambda t: t.draft_position if t.draft_position is not None else 999,
        )
        ratings_rows = (
            await db.execute(
                select(Player, PlayerRating)
                .join(PlayerRating, PlayerRating.player_id == Player.id)
                .where(PlayerRating.snapshot_id == session.snapshot_id)
            )
        ).all()

        candidates: dict[uuid.UUID, DraftCandidate] = {
            p.id: DraftCandidate(
                player_id=str(p.id),
                name=p.name,
                primary_role=p.primary_role,
                primary_overall=r.primary_overall,
            )
            for p, r in ratings_rows
        }

        picks = (
            await db.scalars(
                select(DraftPick)
                .where(DraftPick.session_id == session.id)
                .order_by(DraftPick.pick_number.asc())
            )
        ).all()

        rules = league.rules or {}
        state = SnakeDraftState(
            team_ids=[str(t.id) for t in teams],
            squad_size=int(rules.get("squad_size", 15)),
            role_minimums=dict(rules.get("role_minimums", {})),
            status=session.status.value,
            current_pick_number=session.current_pick_number,
        )
        for pk in picks:
            cand = candidates.get(pk.player_id)
            if cand is not None:
                state.picked_player_ids.add(cand.player_id)
                state.team_rosters[str(pk.team_id)].append(cand)

        return state, teams, candidates

    async def _build_auction_machine(
        self, db: AsyncSession, league: League, session: DraftSession
    ) -> tuple[AuctionDraftState, list[LeagueTeam], dict[uuid.UUID, DraftCandidate]]:
        teams = sorted(
            [t for t in league.teams if not t.is_kicked],
            key=lambda t: t.draft_position if t.draft_position is not None else 999,
        )
        ratings_rows = (
            await db.execute(
                select(Player, PlayerRating)
                .join(PlayerRating, PlayerRating.player_id == Player.id)
                .where(PlayerRating.snapshot_id == session.snapshot_id)
            )
        ).all()
        candidates: dict[uuid.UUID, DraftCandidate] = {
            p.id: DraftCandidate(
                player_id=str(p.id),
                name=p.name,
                primary_role=p.primary_role,
                primary_overall=r.primary_overall,
            )
            for p, r in ratings_rows
        }
        picks = (
            await db.scalars(
                select(DraftPick)
                .where(DraftPick.session_id == session.id)
                .order_by(DraftPick.pick_number.asc())
            )
        ).all()
        rules = league.rules or {}
        pool_cfg = load_auction_pool_config()
        purse = int(rules.get("purse", rules.get("auction_budget", pool_cfg.get("purse", 150))))
        max_squad = int(rules.get("max_squad", rules.get("squad_size", pool_cfg.get("max_squad", 20))))
        role_mins = dict(rules.get("role_minimums", {}))
        min_squad = int(
            rules.get(
                "min_squad",
                min(max_squad, sum(role_mins.values()) or int(pool_cfg.get("min_squad", 15))),
            )
        )
        role_maxs = dict(rules.get("role_maximums") or {})
        if not role_maxs and max_squad > min_squad:
            cap_extra = int(pool_cfg.get("role_cap_extra", 2))
            role_maxs = {r: v + cap_extra for r, v in role_mins.items()}
        base_price = int(rules.get("base_price", base_price_for_purse(purse)))
        done_uids = set(session.done_user_ids or [])
        done_tids = {str(t.id) for t in teams if str(t.user_id) in done_uids}

        state = AuctionDraftState(
            team_ids=[str(t.id) for t in teams],
            squad_size=max_squad,
            min_squad=min_squad,
            role_minimums=role_mins,
            role_maximums=role_maxs,
            budget=purse,
            min_bid=base_price,
            min_increment=int(rules.get("auction_min_increment", 1)),
            use_dynamic_increments=bool(rules.get("use_dynamic_increments", True)),
            done_team_ids=done_tids,
            status=session.status.value,
            nominator_idx=session.nominator_idx,
            nominated_player=candidates.get(session.nominated_player_id)
            if session.nominated_player_id
            else None,
            current_bid=session.current_bid,
            highest_bidder_team_id=str(session.highest_bidder_team_id)
            if session.highest_bidder_team_id
            else None,
            unsold_player_ids=set(session.unsold_player_ids or []),
        )
        for pk in picks:
            cand = candidates.get(pk.player_id)
            if cand is not None:
                state.picked_player_ids.add(cand.player_id)
                state.team_rosters[str(pk.team_id)].append(cand)
                state.team_budgets[str(pk.team_id)] -= pk.price or 1
        return state, teams, candidates

    def _resolve_set_order(self, rules: dict[str, Any]) -> str:
        if "set_order" in rules and rules["set_order"]:
            return str(rules["set_order"])
        if rules.get("auction_order") == "random":
            return "random"
        return "rating_desc"

    async def _build_auction_queue(
        self,
        db: AsyncSession,
        snapshot_id: uuid.UUID,
        set_order: str,
        *,
        num_managers: int = 4,
        fmt: str = "T20",
        rules: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rows = (
            await db.execute(
                select(Player, PlayerRating)
                .join(PlayerRating, PlayerRating.player_id == Player.id)
                .where(PlayerRating.snapshot_id == snapshot_id)
            )
        ).all()

        ext_rows = (
            await db.execute(
                select(PlayerExternalId.player_id, PlayerExternalId.external_id).where(
                    PlayerExternalId.source == "cricsheet"
                )
            )
        ).all()
        cs_by_pid = {str(pid): ext for pid, ext in ext_rows}

        entries: list[dict[str, Any]] = []
        for p, r in rows:
            if not p.auction_role or p.auction_role not in AUCTION_SET_ORDER:
                p.auction_role = derive_auction_role(
                    p.primary_role,
                    bowling_type=r.bowling_type or p.bowling_type,
                    keeping=r.keeping,
                    sample_balls_bat=r.sample_balls_bat,
                    sample_balls_bowl=r.sample_balls_bowl,
                )
            entries.append(
                {
                    "player_id": str(p.id),
                    "cricsheet_id": cs_by_pid.get(str(p.id), ""),
                    "name": p.name,
                    "country": p.country or (r.raw_stats or {}).get("country"),
                    "primary_role": p.primary_role,
                    "auction_role": p.auction_role,
                    "bowling_type": r.bowling_type or p.bowling_type,
                    "primary_overall": r.primary_overall,
                    "raw_stats": r.raw_stats or {},
                }
            )

        slots_override: dict[str, int] | None = None
        if rules and isinstance(rules.get("role_maximums"), dict) and rules["role_maximums"]:
            slots_override = {
                set_r: int(rules["role_maximums"].get(SET_TO_PRIMARY_ROLE[set_r], 0))
                for set_r in AUCTION_SET_ORDER
            }

        sets, relaxation_logs = build_league_auction_pool(
            entries,
            num_managers=max(1, num_managers),
            fmt=fmt,
            set_order=set_order,
            slots_override=slots_override,
        )
        if relaxation_logs:
            print(f"[AuctionPool] Threshold relaxations: {relaxation_logs}")

        return {
            "sets": sets,
            "set_index": 0,
            "set_position": 0,
            "in_unsold_round": False,
            "unsold_queue": [],
            "unsold_reauctioned": [],
            "set_break_until": None,
            "set_break_role": None,
            "set_break_count": 0,
        }

    def _unsold_base_price(self, auc: AuctionDraftState, rules: dict[str, Any]) -> int:
        discount = int(rules.get("unsold_discount_pct", 25))
        return max(1, round(auc.min_bid * (100 - discount) / 100))

    async def _advance_queue_and_nominate_locked(
        self,
        db: AsyncSession,
        league: League,
        session: DraftSession,
        auc: AuctionDraftState,
        candidates: dict[uuid.UUID, DraftCandidate],
        *,
        allow_set_break: bool = True,
    ) -> dict[str, Any]:
        """Advance the role-ordered queue, entering SET_BREAK, nominating next player, or completing."""
        rules = league.rules or {}
        q = dict(session.auction_queue or {})
        sets: list[dict[str, Any]] = list(q.get("sets") or [])
        set_idx = int(q.get("set_index", 0))
        pos = int(q.get("set_position", 0))
        in_unsold = bool(q.get("in_unsold_round", False))
        unsold_queue: list[str] = list(q.get("unsold_queue") or [])
        unsold_mode = str(rules.get("unsold_mode", "end_of_auction"))
        set_break_sec = int(rules.get("set_break_seconds", 10))

        # Clear any stale set break markers
        q["set_break_until"] = None
        q["set_break_role"] = None
        q["set_break_count"] = 0

        def _find_next_in_list(plist: list[str], start_pos: int) -> tuple[int, DraftCandidate] | None:
            for idx in range(start_pos, len(plist)):
                pid_str = plist[idx]
                if pid_str in auc.picked_player_ids:
                    continue
                try:
                    cand = candidates.get(uuid.UUID(pid_str))
                except ValueError:
                    cand = None
                if cand is not None:
                    return idx, cand
            return None

        if in_unsold:
            found = _find_next_in_list(unsold_queue, pos)
            if found is not None:
                idx, cand = found
                q["set_position"] = idx + 1
                session.auction_queue = q
                auc.server_nominate(cand, base_price=self._unsold_base_price(auc, rules))
                session.nominated_player_id = uuid.UUID(cand.player_id)
                session.current_bid = auc.current_bid
                session.highest_bidder_team_id = None
                next_deadline = datetime.now(UTC) + timedelta(seconds=session.pick_timer_seconds)
                session.pick_deadline = next_deadline
                return {"status": "NOMINATED", "deadline": next_deadline}

            # Unsold queue finished
            q["in_unsold_round"] = False
            q["unsold_queue"] = []
            q["set_position"] = 0
            in_unsold = False
            if unsold_mode == "end_of_set":
                set_idx += 1
                q["set_index"] = set_idx
                pos = 0
                if set_idx < len(sets) and allow_set_break and set_break_sec > 0:
                    break_until = datetime.now(UTC) + timedelta(seconds=set_break_sec)
                    next_set = sets[set_idx]
                    q["set_break_until"] = break_until.isoformat()
                    q["set_break_role"] = next_set["role"]
                    q["set_break_count"] = len(next_set["player_ids"])
                    session.auction_queue = q
                    session.nominated_player_id = None
                    session.pick_deadline = None
                    return {
                        "status": "SET_BREAK",
                        "break_until": break_until,
                        "set_break": {
                            "type": "set_break",
                            "set_index": set_idx,
                            "total_sets": len(sets),
                            "set_role": next_set["role"],
                            "set_label": SET_LABELS.get(next_set["role"], next_set["role"]),
                            "player_count": len(next_set["player_ids"]),
                            "break_until": break_until.isoformat(),
                        },
                    }
            else:
                set_idx = len(sets)

        while set_idx < len(sets):
            cur_set = sets[set_idx]
            found = _find_next_in_list(cur_set["player_ids"], pos)
            if found is not None:
                idx, cand = found
                q["set_index"] = set_idx
                q["set_position"] = idx + 1
                session.auction_queue = q
                auc.server_nominate(cand)
                session.nominated_player_id = uuid.UUID(cand.player_id)
                session.current_bid = auc.current_bid
                session.highest_bidder_team_id = None
                next_deadline = datetime.now(UTC) + timedelta(seconds=session.pick_timer_seconds)
                session.pick_deadline = next_deadline
                return {"status": "NOMINATED", "deadline": next_deadline}

            # Current set exhausted
            if unsold_mode == "end_of_set" and unsold_queue:
                found_unsold = _find_next_in_list(unsold_queue, 0)
                if found_unsold is not None:
                    idx, cand = found_unsold
                    q["set_index"] = set_idx
                    q["in_unsold_round"] = True
                    q["set_position"] = idx + 1
                    session.auction_queue = q
                    auc.server_nominate(cand, base_price=self._unsold_base_price(auc, rules))
                    session.nominated_player_id = uuid.UUID(cand.player_id)
                    session.current_bid = auc.current_bid
                    session.highest_bidder_team_id = None
                    next_deadline = datetime.now(UTC) + timedelta(
                        seconds=session.pick_timer_seconds
                    )
                    session.pick_deadline = next_deadline
                    return {"status": "NOMINATED", "deadline": next_deadline}
                q["unsold_queue"] = []
                unsold_queue = []

            set_idx += 1
            pos = 0
            if set_idx < len(sets):
                q["set_index"] = set_idx
                q["set_position"] = 0
                if allow_set_break and set_break_sec > 0:
                    break_until = datetime.now(UTC) + timedelta(seconds=set_break_sec)
                    next_set = sets[set_idx]
                    q["set_break_until"] = break_until.isoformat()
                    q["set_break_role"] = next_set["role"]
                    q["set_break_count"] = len(next_set["player_ids"])
                    session.auction_queue = q
                    session.nominated_player_id = None
                    session.pick_deadline = None
                    return {
                        "status": "SET_BREAK",
                        "break_until": break_until,
                        "set_break": {
                            "type": "set_break",
                            "set_index": set_idx,
                            "total_sets": len(sets),
                            "set_role": next_set["role"],
                            "set_label": SET_LABELS.get(next_set["role"], next_set["role"]),
                            "player_count": len(next_set["player_ids"]),
                            "break_until": break_until.isoformat(),
                        },
                    }

        # All sets finished; check end_of_auction unsold round
        if unsold_mode == "end_of_auction" and unsold_queue:
            found_unsold = _find_next_in_list(unsold_queue, 0)
            if found_unsold is not None:
                q["set_index"] = len(sets)
                q["in_unsold_round"] = True
                if allow_set_break and set_break_sec > 0:
                    q["set_position"] = 0
                    break_until = datetime.now(UTC) + timedelta(seconds=set_break_sec)
                    q["set_break_until"] = break_until.isoformat()
                    q["set_break_role"] = "UNSOLD"
                    q["set_break_count"] = len(unsold_queue)
                    session.auction_queue = q
                    session.nominated_player_id = None
                    session.pick_deadline = None
                    return {
                        "status": "SET_BREAK",
                        "break_until": break_until,
                        "set_break": {
                            "type": "set_break",
                            "set_index": len(sets),
                            "total_sets": len(sets),
                            "set_role": "UNSOLD",
                            "set_label": SET_LABELS["UNSOLD"],
                            "player_count": len(unsold_queue),
                            "break_until": break_until.isoformat(),
                        },
                    }
                idx, cand = found_unsold
                q["set_position"] = idx + 1
                session.auction_queue = q
                auc.server_nominate(cand, base_price=self._unsold_base_price(auc, rules))
                session.nominated_player_id = uuid.UUID(cand.player_id)
                session.current_bid = auc.current_bid
                session.highest_bidder_team_id = None
                next_deadline = datetime.now(UTC) + timedelta(seconds=session.pick_timer_seconds)
                session.pick_deadline = next_deadline
                return {"status": "NOMINATED", "deadline": next_deadline}

        # All sets & unsold round finished -> auto-fill any unfilled slots with cheapest remaining players
        auto_filled = self._auto_fill_unfilled_slots_locked(db, session, auc, candidates, q)
        session.auction_queue = q
        session.nominated_player_id = None
        session.status = DraftStatus.COMPLETED
        session.pick_deadline = None
        league.status = LeagueStatus.IN_SEASON
        return {"status": "COMPLETED", "deadline": None, "auto_filled": auto_filled}

    def _auto_fill_unfilled_slots_locked(
        self,
        db: AsyncSession,
        session: DraftSession,
        auc: AuctionDraftState,
        candidates: dict[uuid.UUID, DraftCandidate],
        q: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Fill any remaining open squad slots with cheapest remaining players at base price."""
        pool_ids: list[str] = []
        for s in q.get("sets") or []:
            pool_ids.extend(s.get("player_ids") or [])
        pool_set = set(pool_ids)

        remaining: list[DraftCandidate] = []
        for c in candidates.values():
            if c.player_id in auc.picked_player_ids:
                continue
            if not pool_set or c.player_id in pool_set:
                remaining.append(c)
        # Cheapest first (lowest overall)
        remaining.sort(key=lambda c: (c.primary_overall, c.name))

        filled_events: list[dict[str, Any]] = []
        pick_num = session.current_pick_number
        num_teams = max(1, len(auc.team_ids))

        target_min = auc.min_squad if auc.min_squad is not None else auc.squad_size
        for tid in auc.team_ids:
            while len(auc.team_rosters[tid]) < target_min and remaining:
                roster = auc.team_rosters[tid]
                role_counts: dict[str, int] = {}
                for p in roster:
                    role_counts[p.primary_role] = role_counts.get(p.primary_role, 0) + 1
                needed_roles = [
                    r for r, req in auc.role_minimums.items() if role_counts.get(r, 0) < req
                ]
                chosen_idx = next(
                    (i for i, c in enumerate(remaining) if c.primary_role in needed_roles),
                    None,
                )
                if chosen_idx is None:
                    chosen_idx = next(
                        (i for i, c in enumerate(remaining) if auc.can_team_pick_role(tid, c.primary_role)),
                        0,
                    )
                cand = remaining.pop(chosen_idx)
                price = min(auc.min_bid, max(0, auc.team_budgets[tid]))
                auc.picked_player_ids.add(cand.player_id)
                auc.team_rosters[tid].append(cand)
                auc.team_budgets[tid] -= price

                round_num = ((pick_num - 1) // num_teams) + 1
                db.add(
                    DraftPick(
                        session_id=session.id,
                        pick_number=pick_num,
                        round_number=round_num,
                        team_id=uuid.UUID(tid),
                        player_id=uuid.UUID(cand.player_id),
                        price=price,
                        is_auto_pick=True,
                    )
                )
                filled_events.append(
                    {
                        "team_id": tid,
                        "player_name": cand.name,
                        "primary_role": cand.primary_role,
                        "price": price,
                    }
                )
                pick_num += 1

        session.current_pick_number = pick_num
        return filled_events

    def _should_close_lot_early(
        self,
        auc: AuctionDraftState,
        teams: list[LeagueTeam],
        passed_user_ids: set[str],
    ) -> bool:
        if auc.nominated_player is None or auc.status != "ACTIVE":
            return False
        ineligible_tids = auc.ineligible_team_ids()
        for t in teams:
            tid = str(t.id)
            if tid == auc.highest_bidder_team_id:
                continue
            if str(t.user_id) in passed_user_ids or tid in ineligible_tids:
                continue
            return False
        return True

    async def _serialize_picks(
        self,
        db: AsyncSession,
        picks: list[DraftPick],
        candidates: dict[uuid.UUID, DraftCandidate],
    ) -> list[dict[str, Any]]:
        if not picks:
            return []
        pids = list({pk.player_id for pk in picks})
        players_map = {
            p.id: p
            for p in (await db.scalars(select(Player).where(Player.id.in_(pids)))).all()
        }
        ext_map = {
            pid: eid
            for pid, eid in (
                await db.execute(
                    select(PlayerExternalId.player_id, PlayerExternalId.external_id).where(
                        PlayerExternalId.player_id.in_(pids),
                        PlayerExternalId.source == "cricsheet",
                    )
                )
            ).all()
        }
        out: list[dict[str, Any]] = []
        for pk in picks:
            cand = candidates.get(pk.player_id)
            p_obj = players_map.get(pk.player_id)
            base_name = cand.name if cand else (p_obj.name if p_obj else "Unknown")
            base_role = cand.primary_role if cand else (p_obj.primary_role if p_obj else "unknown")
            enr = enrich_player_payload(
                cricsheet_id=ext_map.get(pk.player_id),
                name=base_name,
                country=p_obj.country if p_obj else None,
                primary_role=base_role,
                batting_hand=p_obj.batting_hand if p_obj else None,
                bowling_style=p_obj.bowling_style if p_obj else None,
                bowling_type=(p_obj.bowling_type if p_obj else None) or "none",
                image_url=p_obj.image_url if p_obj else None,
                player_category=p_obj.player_category if p_obj else None,
                raw_stats=None,
            )
            out.append(
                {
                    "pick_number": pk.pick_number,
                    "round_number": pk.round_number,
                    "team_id": str(pk.team_id),
                    "player_id": str(pk.player_id),
                    "player_name": enr["name"],
                    "primary_role": enr["primary_role"],
                    "country": enr["country"],
                    "batting_hand": enr["batting_hand"],
                    "bowling_style": enr["bowling_style"],
                    "image_url": enr["image_url"],
                    "player_category": enr["player_category"],
                    "primary_overall": cand.primary_overall if cand else 0,
                    "price": pk.price,
                    "is_auto_pick": pk.is_auto_pick,
                }
            )
        return out

    async def serialize_state(self, db: AsyncSession, league_id: uuid.UUID) -> dict[str, Any]:
        league = await db.scalar(
            select(League)
            .where(League.id == league_id)
            .options(selectinload(League.teams).selectinload(LeagueTeam.user))
        )
        if league is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

        session = await db.scalar(select(DraftSession).where(DraftSession.league_id == league_id))
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Draft has not started."
            )

        state, teams, candidates = await self._build_state_machine(db, league, session)
        picks = (
            await db.scalars(
                select(DraftPick)
                .where(DraftPick.session_id == session.id)
                .order_by(DraftPick.pick_number.asc())
            )
        ).all()
        chats = (
            await db.scalars(
                select(DraftChatMessage)
                .where(DraftChatMessage.session_id == session.id)
                .order_by(DraftChatMessage.created_at.asc())
                .limit(100)
            )
        ).all()

        rules = league.rules or {}
        draft_type = rules.get("draft_type", "snake")
        auction_payload: dict[str, Any] | None = None
        if draft_type == "auction":
            auc, auction_teams, auc_candidates = await self._build_auction_machine(
                db, league, session
            )
            nom_cand = auc.nominated_player
            ineligible_tids = auc.ineligible_team_ids()
            passed_uids = set(session.passed_user_ids or [])
            q = session.auction_queue or {}
            sets = q.get("sets") or []
            set_idx = int(q.get("set_index", 0))
            set_pos = int(q.get("set_position", 0))
            in_unsold = bool(q.get("in_unsold_round", False))
            break_until_raw = q.get("set_break_until")

            if session.status == DraftStatus.COMPLETED:
                phase = "COMPLETED"
            elif break_until_raw:
                phase = "SET_BREAK"
            elif nom_cand:
                phase = "BIDDING"
            else:
                phase = "NOMINATING"

            active_ids: list[str] = []
            active_role = "UNSOLD" if in_unsold else (
                sets[set_idx]["role"] if set_idx < len(sets) else "OPENER"
            )
            if in_unsold:
                active_ids = list(q.get("unsold_queue") or [])
            elif set_idx < len(sets):
                active_ids = list(sets[set_idx].get("player_ids") or [])

            set_break_payload = (
                {
                    "role": q.get("set_break_role"),
                    "label": SET_LABELS.get(str(q.get("set_break_role")), str(q.get("set_break_role"))),
                    "player_count": int(q.get("set_break_count", 0)),
                    "set_index": set_idx,
                    "total_sets": len(sets),
                    "break_until": break_until_raw,
                }
                if break_until_raw
                else None
            )

            nom_rating: PlayerRating | None = None
            nom_player_obj: Player | None = None
            nom_enriched: dict[str, Any] | None = None
            if nom_cand is not None:
                nom_player_obj = await db.get(Player, uuid.UUID(nom_cand.player_id))
                nom_rating = await db.scalar(
                    select(PlayerRating).where(
                        PlayerRating.snapshot_id == session.snapshot_id,
                        PlayerRating.player_id == uuid.UUID(nom_cand.player_id),
                    )
                )
                nom_cs_id = await db.scalar(
                    select(PlayerExternalId.external_id).where(
                        PlayerExternalId.player_id == uuid.UUID(nom_cand.player_id),
                        PlayerExternalId.source == "cricsheet",
                    )
                )
                nom_enriched = enrich_player_payload(
                    cricsheet_id=nom_cs_id,
                    name=nom_cand.name,
                    country=(nom_player_obj.country if nom_player_obj else None)
                    or ((nom_rating.raw_stats or {}).get("country") if nom_rating else None),
                    primary_role=nom_cand.primary_role,
                    batting_hand=nom_player_obj.batting_hand if nom_player_obj else None,
                    bowling_style=nom_player_obj.bowling_style if nom_player_obj else None,
                    bowling_type=(nom_rating.bowling_type if nom_rating else None)
                    or (nom_player_obj.bowling_type if nom_player_obj else None)
                    or "none",
                    image_url=nom_player_obj.image_url if nom_player_obj else None,
                    player_category=nom_player_obj.player_category if nom_player_obj else None,
                    raw_stats=nom_rating.raw_stats if nom_rating else None,
                )

            auction_payload = {
                "phase": phase,
                "nominator_team_id": auc.current_nominator_team_id,
                "nominated_player": {
                    "player_id": nom_cand.player_id,
                    "name": nom_enriched["name"],
                    "country": nom_enriched["country"],
                    "primary_role": nom_enriched["primary_role"],
                    "batting_hand": nom_enriched["batting_hand"],
                    "bowling_style": nom_enriched["bowling_style"],
                    "bowling_type": nom_enriched["bowling_type"],
                    "image_url": nom_enriched["image_url"],
                    "player_category": nom_enriched["player_category"],
                    "primary_overall": nom_cand.primary_overall,
                    "bat_power": nom_rating.bat_power if nom_rating else 50,
                    "bat_tempo": nom_rating.bat_tempo if nom_rating else 50,
                    "bat_consistency": nom_rating.bat_consistency if nom_rating else 50,
                    "bat_anchor": nom_rating.bat_anchor if nom_rating else 50,
                    "bat_vs_pace": nom_rating.bat_vs_pace if nom_rating else 50,
                    "bat_vs_spin": nom_rating.bat_vs_spin if nom_rating else 50,
                    "bat_clutch": nom_rating.bat_clutch if nom_rating else 50,
                    "bowl_wicket_taking": nom_rating.bowl_wicket_taking if nom_rating else 50,
                    "bowl_control": nom_rating.bowl_control if nom_rating else 50,
                    "bowl_powerplay": nom_rating.bowl_powerplay if nom_rating else 50,
                    "bowl_death": nom_rating.bowl_death if nom_rating else 50,
                    "fielding": nom_rating.fielding if nom_rating else 50,
                    "keeping": nom_rating.keeping if nom_rating else 0,
                    "raw_stats": nom_enriched["raw_stats"],
                }
                if nom_cand and nom_enriched
                else None,
                "current_bid": auc.current_bid,
                "next_min_bid": auc.next_min_bid() if nom_cand else auc.min_bid,
                "next_increment": bid_increment_for(auc.current_bid, purse=auc.budget)
                if (nom_cand and auc.highest_bidder_team_id)
                else 0,
                "min_increment": auc.min_increment,
                "base_price": auc.min_bid,
                "purse": auc.budget,
                "min_squad": auc.min_squad,
                "max_squad": auc.squad_size,
                "done_user_ids": sorted(session.done_user_ids or []),
                "done_team_ids": sorted(auc.done_team_ids),
                "unmet_minimums": {tid: auc.unmet_role_minimums(tid) for tid in auc.team_ids},
                "can_mark_done": {tid: auc.can_team_mark_done(tid) for tid in auc.team_ids},
                "bid_timer_seconds": session.pick_timer_seconds,
                "bid_reset_min_seconds": BID_RESET_MIN_SECONDS,
                "highest_bidder_team_id": auc.highest_bidder_team_id,
                "team_budgets": auc.team_budgets,
                "max_bids": {tid: auc.max_bid_for_team(tid) for tid in auc.team_ids},
                "can_bid_roles": {
                    tid: auc.can_team_pick_role(tid, nom_cand.primary_role)
                    if nom_cand
                    else False
                    for tid in auc.team_ids
                },
                "passed_user_ids": sorted(passed_uids),
                "passed_team_ids": [
                    str(t.id) for t in auction_teams if str(t.user_id) in passed_uids
                ],
                "ineligible_team_ids": sorted(ineligible_tids),
                "ineligible_user_ids": [
                    str(t.user_id) for t in auction_teams if str(t.id) in ineligible_tids
                ],
                "set_order_list": [s["role"] for s in sets] if sets else list(AUCTION_SET_ORDER),
                "current_set": {
                    "role": active_role,
                    "label": SET_LABELS.get(active_role, active_role),
                    "set_index": set_idx,
                    "total_sets": len(sets),
                    "player_position": min(set_pos, len(active_ids)),
                    "set_total": len(active_ids),
                    "in_unsold_round": in_unsold,
                },
                "set_break": set_break_payload,
            }

        return {
            "type": "draft_state",
            "league_id": str(league.id),
            "league_name": league.name,
            "commissioner_id": str(league.commissioner_id),
            "format": league.format.value,
            "draft_type": draft_type,
            "rules": league.rules,
            "auction": auction_payload,
            "session": {
                "id": str(session.id),
                "status": session.status.value,
                "current_pick_number": session.current_pick_number,
                "current_round": state.current_round
                if session.status != DraftStatus.COMPLETED
                else None,
                "total_picks": session.total_picks,
                "current_team_id": state.current_team_id,
                "pick_timer_seconds": session.pick_timer_seconds,
                "pick_deadline": _ensure_utc(session.pick_deadline).isoformat()
                if session.pick_deadline
                else None,
                "paused_remaining_seconds": session.paused_remaining_seconds,
            },
            "teams": [
                {
                    "id": str(t.id),
                    "user_id": str(t.user_id),
                    "username": t.user.username,
                    "team_name": t.team_name,
                    "draft_position": t.draft_position,
                }
                for t in teams
            ],
            "picks": await self._serialize_picks(db, picks, candidates),
            "chat": [
                {
                    "id": str(c.id),
                    "username": c.username,
                    "message": c.message,
                    "created_at": c.created_at.isoformat(),
                }
                for c in chats
            ],
            "server_time": datetime.now(UTC).isoformat(),
        }

    async def start_draft(
        self, db: AsyncSession, league_id: uuid.UUID, user: User
    ) -> dict[str, Any]:
        league = await db.scalar(
            select(League).where(League.id == league_id).options(selectinload(League.teams))
        )
        if league is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")
        if league.commissioner_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the commissioner can start the draft.",
            )
        if league.status != LeagueStatus.LOBBY:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Draft can only be started from the lobby.",
            )

        active_teams = [t for t in league.teams if not t.is_kicked]
        if len(active_teams) < 4:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="At least 4 teams are required to start the draft.",
            )

        snapshot = await db.scalar(
            select(RatingSnapshot)
            .where(RatingSnapshot.format == league.format)
            .order_by(desc(RatingSnapshot.created_at))
            .limit(1)
        )
        if snapshot is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Ratings not built for {league.format.value} yet.",
            )

        random.shuffle(active_teams)
        for pos, team in enumerate(active_teams):
            team.draft_position = pos

        rules = league.rules or {}
        squad_size = int(rules.get("squad_size", 15))
        draft_type = rules.get("draft_type", "snake")
        timer_sec = (
            int(rules.get("bid_timer_seconds", BID_TIMER_SECONDS))
            if draft_type == "auction"
            else int(rules.get("pick_timer_seconds", 60))
        )
        deadline = datetime.now(UTC) + timedelta(seconds=timer_sec)

        session = DraftSession(
            league_id=league.id,
            snapshot_id=snapshot.id,
            status=DraftStatus.ACTIVE,
            current_pick_number=1,
            total_picks=len(active_teams) * squad_size,
            pick_timer_seconds=timer_sec,
            pick_deadline=deadline,
        )
        league.status = LeagueStatus.DRAFTING
        db.add(session)
        await db.flush()

        if draft_type == "auction":
            set_order = self._resolve_set_order(rules)
            session.auction_queue = await self._build_auction_queue(
                db,
                snapshot.id,
                set_order,
                num_managers=len(active_teams),
                fmt=league.format.value,
                rules=rules,
            )
            auc, _, candidates = await self._build_auction_machine(db, league, session)
            adv = await self._advance_queue_and_nominate_locked(
                db, league, session, auc, candidates, allow_set_break=False
            )
            deadline = adv.get("deadline")
        else:
            pass

        await db.commit()
        self._schedule_timer(league.id, deadline)
        payload = await self.serialize_state(db, league.id)
        await self.broadcast(
            league.id,
            {
                "type": "AUCTION_STARTING",
                "league_id": str(league.id),
                "countdown": 0,
            },
        )
        await self.broadcast(
            league.id,
            {
                "type": "AUCTION_STARTED",
                "league_id": str(league.id),
                "draft": payload,
            },
        )
        await self.broadcast(league.id, payload)
        return payload

    async def serialize_league_snapshot(
        self, db: AsyncSession, league_id: uuid.UUID
    ) -> dict[str, Any]:
        league = await db.scalar(
            select(League)
            .where(League.id == league_id)
            .options(selectinload(League.teams).selectinload(LeagueTeam.user))
        )
        if league is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="League not found.")

        active_teams = sorted(
            [t for t in league.teams if not t.is_kicked],
            key=lambda t: t.joined_at,
        )
        draft_payload: dict[str, Any] | None = None
        if league.status != LeagueStatus.LOBBY:
            sess = await db.scalar(select(DraftSession).where(DraftSession.league_id == league_id))
            if sess is not None:
                draft_payload = await self.serialize_state(db, league_id)

        return {
            "type": "league_snapshot",
            "league": {
                "id": str(league.id),
                "name": league.name,
                "invite_code": league.invite_code,
                "commissioner_id": str(league.commissioner_id),
                "format": league.format.value,
                "status": league.status.value,
                "max_teams": league.max_teams,
                "rules": league.rules,
                "created_at": league.created_at.isoformat(),
                "team_count": len(active_teams),
                "teams": [
                    {
                        "id": str(t.id),
                        "user_id": str(t.user_id),
                        "username": t.user.username,
                        "team_name": t.team_name,
                        "draft_position": t.draft_position,
                        "joined_at": t.joined_at.isoformat(),
                    }
                    for t in active_teams
                ],
            },
            "online_user_ids": self.get_online_user_ids(league_id),
            "ready_user_ids": self.get_ready_user_ids(league_id),
            "draft": draft_payload,
            "server_time": datetime.now(UTC).isoformat(),
        }

    async def make_pick(
        self,
        league_id: uuid.UUID,
        user_id: uuid.UUID | None,
        player_id: uuid.UUID | None = None,
        is_auto_pick: bool = False,
    ) -> dict[str, Any]:
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League)
                    .where(League.id == league_id)
                    .options(selectinload(League.teams))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")

                state, teams, candidates = await self._build_state_machine(db, league, session)
                if state.status != "ACTIVE" or state.current_team_id is None:
                    raise DraftRuleError("Draft is not active.")

                if is_auto_pick:
                    team_id_str = state.current_team_id
                    cand = state.choose_auto_pick(list(candidates.values()))
                    chosen_player_uuid = uuid.UUID(cand.player_id)
                else:
                    team = next((t for t in teams if t.user_id == user_id), None)
                    if team is None:
                        raise DraftRuleError("You do not have a team in this league.")
                    team_id_str = str(team.id)
                    if player_id is None or player_id not in candidates:
                        raise DraftRuleError("Invalid player.")
                    cand = candidates[player_id]
                    chosen_player_uuid = player_id

                pick_num, round_num = state.make_pick(team_id_str, cand)

                db.add(
                    DraftPick(
                        session_id=session.id,
                        pick_number=pick_num,
                        round_number=round_num,
                        team_id=uuid.UUID(team_id_str),
                        player_id=chosen_player_uuid,
                        is_auto_pick=is_auto_pick,
                    )
                )

                session.current_pick_number = state.current_pick_number
                if state.status == "COMPLETED":
                    session.status = DraftStatus.COMPLETED
                    session.pick_deadline = None
                    league.status = LeagueStatus.IN_SEASON
                    next_deadline = None
                else:
                    next_deadline = datetime.now(UTC) + timedelta(seconds=session.pick_timer_seconds)
                    session.pick_deadline = next_deadline

                await db.commit()
                self._schedule_timer(league_id, next_deadline)
                payload = await self.serialize_state(db, league_id)

        await self.broadcast(league_id, payload)
        return payload

    async def place_bid(
        self,
        league_id: uuid.UUID,
        user_id: uuid.UUID,
        amount: int,
    ) -> dict[str, Any]:
        early_close_payload: dict[str, Any] | None = None
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League).where(League.id == league_id).options(selectinload(League.teams))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")

                now = datetime.now(UTC)
                deadline_utc = _ensure_utc(session.pick_deadline)
                if deadline_utc is not None and now > deadline_utc:
                    raise DraftRuleError("Bidding deadline has passed.")

                passed_uids = set(session.passed_user_ids or [])
                if str(user_id) in passed_uids:
                    raise DraftRuleError("You have already passed on this lot.")

                auc, teams, _ = await self._build_auction_machine(db, league, session)
                team = next((t for t in teams if t.user_id == user_id), None)
                if team is None:
                    raise DraftRuleError("You do not have a team in this league.")

                auc.place_bid(str(team.id), amount)

                reset_deadline = now + timedelta(seconds=BID_RESET_MIN_SECONDS)
                next_deadline = (
                    max(deadline_utc, reset_deadline) if deadline_utc else reset_deadline
                )
                session.current_bid = auc.current_bid
                session.highest_bidder_team_id = team.id
                session.pick_deadline = next_deadline

                bid_event = {
                    "type": "bid_placed",
                    "team_id": str(team.id),
                    "team_name": team.team_name,
                    "amount": auc.current_bid,
                    "deadline": next_deadline.isoformat(),
                }

                if self._should_close_lot_early(auc, teams, passed_uids):
                    await self.broadcast(league_id, bid_event)
                    early_close_payload = await self._close_auction_lot_locked(db, league, session)
                else:
                    await db.commit()
                    self._schedule_timer(league_id, next_deadline)
                    payload = await self.serialize_state(db, league_id)

        if early_close_payload is not None:
            return early_close_payload

        await self.broadcast(league_id, bid_event)
        await self.broadcast(league_id, payload)
        return payload

    async def mark_done(
        self, league_id: uuid.UUID, user_id: uuid.UUID, done: bool = True
    ) -> dict[str, Any]:
        early_close_payload: dict[str, Any] | None = None
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League)
                    .where(League.id == league_id)
                    .options(selectinload(League.teams).selectinload(LeagueTeam.user))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")
                if session.status != DraftStatus.ACTIVE:
                    raise DraftRuleError("Auction is not active.")

                auc, teams, candidates = await self._build_auction_machine(db, league, session)
                team = next((t for t in teams if t.user_id == user_id), None)
                if team is None:
                    raise DraftRuleError("You do not have a team in this league.")

                done_list = list(session.done_user_ids or [])
                uid_str = str(user_id)
                if done:
                    if not auc.can_team_mark_done(str(team.id)):
                        raise DraftRuleError(
                            f"Cannot finish yet: need at least {auc.min_squad} players and all role minimums met."
                        )
                    if uid_str not in done_list:
                        done_list.append(uid_str)
                    auc.done_team_ids.add(str(team.id))
                    # Auto-pass on current lot if not leading
                    passed = list(session.passed_user_ids or [])
                    if (
                        auc.nominated_player is not None
                        and str(team.id) != auc.highest_bidder_team_id
                        and uid_str not in passed
                    ):
                        passed.append(uid_str)
                        session.passed_user_ids = passed
                else:
                    if uid_str in done_list:
                        done_list.remove(uid_str)
                    auc.done_team_ids.discard(str(team.id))

                session.done_user_ids = done_list
                done_event = {
                    "type": "manager_done_changed",
                    "user_id": uid_str,
                    "team_id": str(team.id),
                    "done": done,
                    "done_user_ids": sorted(done_list),
                }

                # Complete auction immediately if every team is at max_squad or marked done
                if all(
                    len(auc.team_rosters[tid]) >= auc.squad_size or tid in auc.done_team_ids
                    for tid in auc.team_ids
                ):
                    session.nominated_player_id = None
                    session.status = DraftStatus.COMPLETED
                    session.pick_deadline = None
                    league.status = LeagueStatus.IN_SEASON
                    await db.commit()
                    self._schedule_timer(league_id, None)
                    payload = await self.serialize_state(db, league_id)
                    await self.broadcast(league_id, done_event)
                    await self.broadcast(league_id, payload)
                    return payload

                if auc.nominated_player is not None and self._should_close_lot_early(
                    auc, teams, set(session.passed_user_ids or [])
                ):
                    await self.broadcast(league_id, done_event)
                    early_close_payload = await self._close_auction_lot_locked(db, league, session)
                else:
                    await db.commit()
                    payload = await self.serialize_state(db, league_id)

        if early_close_payload is not None:
            return early_close_payload

        await self.broadcast(league_id, done_event)
        await self.broadcast(league_id, payload)
        return payload

    async def pass_lot(self, league_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, Any]:
        early_close_payload: dict[str, Any] | None = None
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League)
                    .where(League.id == league_id)
                    .options(selectinload(League.teams).selectinload(LeagueTeam.user))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")
                if session.status != DraftStatus.ACTIVE or session.nominated_player_id is None:
                    raise DraftRuleError("Auction is not currently in bidding.")

                auc, teams, _ = await self._build_auction_machine(db, league, session)
                team = next((t for t in teams if t.user_id == user_id), None)
                if team is None:
                    raise DraftRuleError("You do not have a team in this league.")
                if str(team.id) == auc.highest_bidder_team_id:
                    raise DraftRuleError("Current leader cannot pass.")

                passed = list(session.passed_user_ids or [])
                if str(user_id) in passed:
                    raise DraftRuleError("You have already passed on this lot.")
                passed.append(str(user_id))
                session.passed_user_ids = passed

                username = team.user.username if team.user else team.team_name
                pass_event = {
                    "type": "user_passed",
                    "user_id": str(user_id),
                    "team_id": str(team.id),
                    "username": username,
                    "team_name": team.team_name,
                }

                if self._should_close_lot_early(auc, teams, set(passed)):
                    await self.broadcast(league_id, pass_event)
                    early_close_payload = await self._close_auction_lot_locked(db, league, session)
                else:
                    await db.commit()
                    payload = await self.serialize_state(db, league_id)

        if early_close_payload is not None:
            return early_close_payload

        await self.broadcast(league_id, pass_event)
        await self.broadcast(league_id, payload)
        return payload

    async def skip_player(self, league_id: uuid.UUID, user: User) -> dict[str, Any]:
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League).where(League.id == league_id).options(selectinload(League.teams))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")
                if league.commissioner_id != user.id:
                    raise DraftRuleError("Only the commissioner can skip a player.")
                return await self._mark_unsold_and_advance_locked(db, league, session)

    async def _mark_unsold_and_advance_locked(
        self, db: AsyncSession, league: League, session: DraftSession
    ) -> dict[str, Any]:
        if session.status != DraftStatus.ACTIVE or session.nominated_player_id is None:
            return await self.serialize_state(db, league.id)

        auc, _, candidates = await self._build_auction_machine(db, league, session)
        unsold_player = auc.nominated_player
        unsold_name = unsold_player.name if unsold_player else None
        if unsold_player is not None:
            auc.mark_unsold()

        q = dict(session.auction_queue or {})
        if unsold_player is not None and not q.get("in_unsold_round"):
            uq = list(q.get("unsold_queue") or [])
            if unsold_player.player_id not in uq:
                uq.append(unsold_player.player_id)
            q["unsold_queue"] = uq
        session.auction_queue = q

        session.unsold_player_ids = list(auc.unsold_player_ids)
        session.highest_bidder_team_id = None
        session.current_bid = 0
        session.passed_user_ids = []

        schedule_next_lot = False
        set_break_event: dict[str, Any] | None = None
        break_until: datetime | None = None
        next_deadline: datetime | None = None

        if NEXT_LOT_DELAY_SECONDS > 0:
            session.nominated_player_id = None
            session.pick_deadline = None
            schedule_next_lot = True
        else:
            adv = await self._advance_queue_and_nominate_locked(
                db, league, session, auc, candidates, allow_set_break=True
            )
            if adv["status"] == "NOMINATED":
                next_deadline = adv.get("deadline")
            elif adv["status"] == "SET_BREAK":
                break_until = adv.get("break_until")
                set_break_event = adv.get("set_break")

        await db.commit()
        self._schedule_timer(league.id, next_deadline)
        if schedule_next_lot:
            self._schedule_next_lot(league.id, NEXT_LOT_DELAY_SECONDS)
        if break_until is not None:
            self._schedule_set_break(league.id, break_until)
        payload = await self.serialize_state(db, league.id)
        if unsold_name:
            await self.broadcast(
                league.id, {"type": "lot_unsold", "player_name": unsold_name}
            )
        if set_break_event is not None:
            await self.broadcast(league.id, set_break_event)
        await self.broadcast(league.id, payload)
        return payload

    async def _close_auction_lot_locked(
        self, db: AsyncSession, league: League, session: DraftSession
    ) -> dict[str, Any]:
        if session.status != DraftStatus.ACTIVE or session.nominated_player_id is None:
            return await self.serialize_state(db, league.id)

        auc, teams, candidates = await self._build_auction_machine(db, league, session)
        if auc.nominated_player is None:
            return await self.serialize_state(db, league.id)
        if auc.highest_bidder_team_id is None:
            return await self._mark_unsold_and_advance_locked(db, league, session)

        winner_id, player, price = auc.close_lot()
        pick_num = session.current_pick_number
        round_num = ((pick_num - 1) // len(auc.team_ids)) + 1
        db.add(
            DraftPick(
                session_id=session.id,
                pick_number=pick_num,
                round_number=round_num,
                team_id=uuid.UUID(winner_id),
                player_id=uuid.UUID(player.player_id),
                price=price,
                is_auto_pick=False,
            )
        )

        session.highest_bidder_team_id = None
        session.current_bid = 0
        session.passed_user_ids = []
        session.nominator_idx = auc.nominator_idx

        schedule_next_lot = False
        set_break_event: dict[str, Any] | None = None
        break_until: datetime | None = None
        next_deadline: datetime | None = None

        if auc.status == "COMPLETED":
            session.nominated_player_id = None
            session.status = DraftStatus.COMPLETED
            session.current_pick_number = session.total_picks + 1
            session.pick_deadline = None
            league.status = LeagueStatus.IN_SEASON
        elif NEXT_LOT_DELAY_SECONDS > 0:
            session.current_pick_number = pick_num + 1
            session.nominated_player_id = None
            session.pick_deadline = None
            schedule_next_lot = True
        else:
            session.current_pick_number = pick_num + 1
            adv = await self._advance_queue_and_nominate_locked(
                db, league, session, auc, candidates, allow_set_break=True
            )
            if adv["status"] == "NOMINATED":
                next_deadline = adv.get("deadline")
            elif adv["status"] == "SET_BREAK":
                break_until = adv.get("break_until")
                set_break_event = adv.get("set_break")

        await db.commit()
        self._schedule_timer(league.id, next_deadline)
        if schedule_next_lot:
            self._schedule_next_lot(league.id, NEXT_LOT_DELAY_SECONDS)
        if break_until is not None:
            self._schedule_set_break(league.id, break_until)
        payload = await self.serialize_state(db, league.id)
        winner_team = next((t for t in teams if str(t.id) == winner_id), None)

        await self.broadcast(
            league.id,
            {
                "type": "lot_sold",
                "player_name": player.name,
                "team_id": winner_id,
                "team_name": winner_team.team_name if winner_team else "",
                "price": price,
                "lot_number": pick_num,
            },
        )
        if set_break_event is not None:
            await self.broadcast(league.id, set_break_event)
        await self.broadcast(league.id, payload)
        return payload

    async def nominate_next_lot(self, league_id: uuid.UUID) -> None:
        set_break_event: dict[str, Any] | None = None
        break_until: datetime | None = None
        next_deadline: datetime | None = None
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League).where(League.id == league_id).options(selectinload(League.teams))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if (
                    league is None
                    or session is None
                    or session.status != DraftStatus.ACTIVE
                    or session.nominated_player_id is not None
                ):
                    return

                auc, _, candidates = await self._build_auction_machine(db, league, session)
                session.passed_user_ids = []
                adv = await self._advance_queue_and_nominate_locked(
                    db, league, session, auc, candidates, allow_set_break=True
                )
                if adv["status"] == "NOMINATED":
                    next_deadline = adv.get("deadline")
                elif adv["status"] == "SET_BREAK":
                    break_until = adv.get("break_until")
                    set_break_event = adv.get("set_break")

                await db.commit()
                self._schedule_timer(league_id, next_deadline)
                if break_until is not None:
                    self._schedule_set_break(league_id, break_until)
                payload = await self.serialize_state(db, league_id)

        if set_break_event is not None:
            await self.broadcast(league_id, set_break_event)
        await self.broadcast(league_id, payload)

    async def finish_set_break(self, league_id: uuid.UUID) -> dict[str, Any] | None:
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League).where(League.id == league_id).options(selectinload(League.teams))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if (
                    league is None
                    or session is None
                    or session.status != DraftStatus.ACTIVE
                    or session.nominated_player_id is not None
                ):
                    return None
                q = dict(session.auction_queue or {})
                if not q.get("set_break_until"):
                    return None

                auc, _, candidates = await self._build_auction_machine(db, league, session)
                session.passed_user_ids = []
                adv = await self._advance_queue_and_nominate_locked(
                    db, league, session, auc, candidates, allow_set_break=False
                )
                next_deadline = adv.get("deadline")
                await db.commit()
                self._schedule_timer(league_id, next_deadline)
                payload = await self.serialize_state(db, league_id)

        await self.broadcast(league_id, payload)
        return payload

    async def skip_set_break(self, league_id: uuid.UUID, user: User) -> dict[str, Any]:
        async with async_session_maker() as db:
            league = await db.scalar(select(League).where(League.id == league_id))
            if league is None:
                raise DraftRuleError("League not found.")
            if league.commissioner_id != user.id:
                raise DraftRuleError("Only the commissioner can skip the set break.")
        existing = self._set_break_tasks.pop(league_id, None)
        if existing and not existing.done():
            existing.cancel()
        payload = await self.finish_set_break(league_id)
        if payload is None:
            async with async_session_maker() as db:
                return await self.serialize_state(db, league_id)
        return payload

    async def close_auction_lot(self, league_id: uuid.UUID) -> dict[str, Any]:
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(
                    select(League).where(League.id == league_id).options(selectinload(League.teams))
                )
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")
                return await self._close_auction_lot_locked(db, league, session)

    async def auto_pick_if_expired(self, league_id: uuid.UUID) -> None:
        try:
            async with async_session_maker() as db:
                league = await db.scalar(select(League).where(League.id == league_id))
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if (
                    league is None
                    or session is None
                    or session.status != DraftStatus.ACTIVE
                    or session.pick_deadline is None
                ):
                    return
                deadline_utc = _ensure_utc(session.pick_deadline)
                if deadline_utc is None or datetime.now(UTC) < deadline_utc:
                    return
                draft_type = (league.rules or {}).get("draft_type", "snake")
                has_bidder = session.highest_bidder_team_id is not None

            if draft_type != "auction":
                await self.make_pick(league_id, user_id=None, player_id=None, is_auto_pick=True)
                return

            if has_bidder:
                await self.broadcast(league_id, {"type": "auction_call", "call": "going_once"})
                await asyncio.sleep(GOING_CALL_DELAY_SECONDS)
                if await self._deadline_was_extended(league_id):
                    return
                await self.broadcast(league_id, {"type": "auction_call", "call": "going_twice"})
                await asyncio.sleep(GOING_CALL_DELAY_SECONDS)
                if await self._deadline_was_extended(league_id):
                    return

            await self.close_auction_lot(league_id)
        except DraftRuleError:
            pass

    async def _deadline_was_extended(self, league_id: uuid.UUID) -> bool:
        async with async_session_maker() as db:
            session = await db.scalar(
                select(DraftSession).where(DraftSession.league_id == league_id)
            )
            if session is None or session.status != DraftStatus.ACTIVE:
                return True
            deadline_utc = _ensure_utc(session.pick_deadline)
            return deadline_utc is not None and datetime.now(UTC) < deadline_utc

    async def pause_or_resume(
        self, league_id: uuid.UUID, user: User, pause: bool
    ) -> dict[str, Any]:
        async with self.bus.room_lock(league_id):
            async with async_session_maker() as db:
                league = await db.scalar(select(League).where(League.id == league_id))
                session = await db.scalar(
                    select(DraftSession).where(DraftSession.league_id == league_id)
                )
                if league is None or session is None:
                    raise DraftRuleError("Draft session not found.")
                if league.commissioner_id != user.id:
                    raise DraftRuleError("Only the commissioner can pause or resume the draft.")

                if pause:
                    if session.status != DraftStatus.ACTIVE:
                        raise DraftRuleError("Draft is not active.")
                    deadline_utc = _ensure_utc(session.pick_deadline)
                    rem = (
                        max(1, int((deadline_utc - datetime.now(UTC)).total_seconds()))
                        if deadline_utc
                        else 0
                    )
                    session.status = DraftStatus.PAUSED
                    session.paused_remaining_seconds = rem
                    session.pick_deadline = None
                    next_deadline = None
                else:
                    if session.status != DraftStatus.PAUSED:
                        raise DraftRuleError("Draft is not paused.")
                    rem = session.paused_remaining_seconds or session.pick_timer_seconds
                    next_deadline = datetime.now(UTC) + timedelta(seconds=rem)
                    session.status = DraftStatus.ACTIVE
                    session.paused_remaining_seconds = None
                    session.pick_deadline = next_deadline

                await db.commit()
                self._schedule_timer(league_id, next_deadline)
                payload = await self.serialize_state(db, league_id)

        await self.broadcast(league_id, payload)
        return payload

    async def add_chat(self, league_id: uuid.UUID, user: User, message: str) -> None:
        text_msg = message.strip()
        if not text_msg:
            return
        async with async_session_maker() as db:
            session = await db.scalar(
                select(DraftSession).where(DraftSession.league_id == league_id)
            )
            if session is None:
                return
            msg = DraftChatMessage(
                session_id=session.id,
                user_id=user.id,
                username=user.username,
                message=text_msg[:500],
            )
            db.add(msg)
            await db.commit()
            await db.refresh(msg)
            chat_payload = {
                "type": "chat_message",
                "message": {
                    "id": str(msg.id),
                    "username": msg.username,
                    "message": msg.message,
                    "created_at": msg.created_at.isoformat(),
                },
            }
        await self.broadcast(league_id, chat_payload)


draft_manager = DraftRoomManager()
