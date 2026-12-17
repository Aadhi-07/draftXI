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
from app.draft.auction_state_machine import AuctionDraftState
from app.draft.redis_bus import RedisRoomBus
from app.draft.state_machine import DraftCandidate, DraftRuleError, SnakeDraftState
from app.models.draft import DraftChatMessage, DraftPick, DraftSession, DraftStatus
from app.models.league import League, LeagueStatus, LeagueTeam
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.user import User

SOFT_CLOSE_SECONDS = 8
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
        self._timers: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._next_lot_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self.bus = RedisRoomBus()

    async def connect(self, league_id: uuid.UUID, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.setdefault(league_id, set()).add(ws)

    def disconnect(self, league_id: uuid.UUID, ws: WebSocket) -> None:
        conns = self._connections.get(league_id)
        if conns and ws in conns:
            conns.remove(ws)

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
                    if sess.pick_deadline is not None:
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
        state = AuctionDraftState(
            team_ids=[str(t.id) for t in teams],
            squad_size=int(rules.get("squad_size", 15)),
            role_minimums=dict(rules.get("role_minimums", {})),
            budget=int(rules.get("auction_budget", 100)),
            min_increment=int(rules.get("auction_min_increment", 1)),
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

    def _pick_next_auction_candidate(
        self,
        auc: AuctionDraftState,
        candidates: dict[uuid.UUID, DraftCandidate],
        order_mode: str,
        recycle_unsold: bool = True,
    ) -> DraftCandidate | None:
        available = [
            c
            for c in candidates.values()
            if c.player_id not in auc.picked_player_ids
            and c.player_id not in auc.unsold_player_ids
        ]
        if not available and recycle_unsold and auc.unsold_player_ids:
            # Recycle unsold players if pool exhausted
            auc.unsold_player_ids.clear()
            available = [
                c for c in candidates.values() if c.player_id not in auc.picked_player_ids
            ]
        if not available:
            return None
        if order_mode == "random":
            return random.choice(available)
        available.sort(key=lambda c: c.primary_overall, reverse=True)
        return available[0]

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
            auc, auction_teams, _ = await self._build_auction_machine(db, league, session)
            nom_cand = auc.nominated_player
            ineligible_tids = auc.ineligible_team_ids()
            passed_uids = set(session.passed_user_ids or [])
            auction_payload = {
                "phase": "COMPLETED"
                if session.status == DraftStatus.COMPLETED
                else "BIDDING"
                if nom_cand
                else "NOMINATING",
                "nominator_team_id": auc.current_nominator_team_id,
                "nominated_player": {
                    "player_id": nom_cand.player_id,
                    "name": nom_cand.name,
                    "primary_role": nom_cand.primary_role,
                    "primary_overall": nom_cand.primary_overall,
                }
                if nom_cand
                else None,
                "current_bid": auc.current_bid,
                "min_increment": auc.min_increment,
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
            "picks": [
                {
                    "pick_number": pk.pick_number,
                    "round_number": pk.round_number,
                    "team_id": str(pk.team_id),
                    "player_id": str(pk.player_id),
                    "player_name": candidates[pk.player_id].name
                    if pk.player_id in candidates
                    else "Unknown",
                    "primary_role": candidates[pk.player_id].primary_role
                    if pk.player_id in candidates
                    else "unknown",
                    "primary_overall": candidates[pk.player_id].primary_overall
                    if pk.player_id in candidates
                    else 0,
                    "price": pk.price,
                    "is_auto_pick": pk.is_auto_pick,
                }
                for pk in picks
            ],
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
        timer_sec = int(rules.get("pick_timer_seconds", 60))
        draft_type = rules.get("draft_type", "snake")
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
            auc, _, candidates = await self._build_auction_machine(db, league, session)
            cand = self._pick_next_auction_candidate(
                auc, candidates, order_mode=str(rules.get("auction_order", "overall"))
            )
            if cand is not None:
                auc.server_nominate(cand)
                session.nominated_player_id = uuid.UUID(cand.player_id)
                session.current_bid = auc.current_bid
                session.highest_bidder_team_id = None

        await db.commit()
        self._schedule_timer(league.id, deadline)
        payload = await self.serialize_state(db, league.id)
        await self.broadcast(league.id, payload)
        return payload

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

                soft_close_deadline = now + timedelta(seconds=SOFT_CLOSE_SECONDS)
                next_deadline = (
                    max(deadline_utc, soft_close_deadline) if deadline_utc else soft_close_deadline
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
        unsold_name = auc.nominated_player.name if auc.nominated_player else None
        if auc.nominated_player is not None:
            auc.mark_unsold()

        rules = league.rules or {}
        recycle_unsold = bool(rules.get("recycle_unsold_players", True))
        order_mode = str(rules.get("auction_order", "overall"))

        session.unsold_player_ids = list(auc.unsold_player_ids)
        session.highest_bidder_team_id = None
        session.current_bid = 0
        session.passed_user_ids = []

        schedule_next_lot = False
        if NEXT_LOT_DELAY_SECONDS > 0:
            has_next = (
                self._pick_next_auction_candidate(
                    auc, candidates, order_mode=order_mode, recycle_unsold=recycle_unsold
                )
                is not None
            )
            session.nominated_player_id = None
            session.pick_deadline = None
            next_deadline = None
            if not has_next:
                session.status = DraftStatus.COMPLETED
                league.status = LeagueStatus.IN_SEASON
            else:
                schedule_next_lot = True
        else:
            next_cand = self._pick_next_auction_candidate(
                auc, candidates, order_mode=order_mode, recycle_unsold=recycle_unsold
            )
            session.unsold_player_ids = list(auc.unsold_player_ids)
            if next_cand is None:
                session.nominated_player_id = None
                session.status = DraftStatus.COMPLETED
                session.pick_deadline = None
                league.status = LeagueStatus.IN_SEASON
                next_deadline = None
            else:
                auc.server_nominate(next_cand)
                session.nominated_player_id = uuid.UUID(next_cand.player_id)
                session.current_bid = auc.current_bid
                next_deadline = datetime.now(UTC) + timedelta(seconds=session.pick_timer_seconds)
                session.pick_deadline = next_deadline

        await db.commit()
        self._schedule_timer(league.id, next_deadline)
        if schedule_next_lot:
            self._schedule_next_lot(league.id, NEXT_LOT_DELAY_SECONDS)
        payload = await self.serialize_state(db, league.id)
        if unsold_name:
            await self.broadcast(
                league.id, {"type": "lot_unsold", "player_name": unsold_name}
            )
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
        rules = league.rules or {}
        recycle_unsold = bool(rules.get("recycle_unsold_players", True))
        order_mode = str(rules.get("auction_order", "overall"))

        if auc.status == "COMPLETED":
            session.nominated_player_id = None
            session.status = DraftStatus.COMPLETED
            session.current_pick_number = session.total_picks + 1
            session.pick_deadline = None
            league.status = LeagueStatus.IN_SEASON
            next_deadline = None
        elif NEXT_LOT_DELAY_SECONDS > 0:
            session.current_pick_number = pick_num + 1
            session.nominated_player_id = None
            session.pick_deadline = None
            next_deadline = None
            schedule_next_lot = True
        else:
            session.current_pick_number = pick_num + 1
            next_cand = self._pick_next_auction_candidate(
                auc, candidates, order_mode=order_mode, recycle_unsold=recycle_unsold
            )
            session.unsold_player_ids = list(auc.unsold_player_ids)
            if next_cand is None:
                session.nominated_player_id = None
                session.status = DraftStatus.COMPLETED
                session.pick_deadline = None
                league.status = LeagueStatus.IN_SEASON
                next_deadline = None
            else:
                auc.server_nominate(next_cand)
                session.nominated_player_id = uuid.UUID(next_cand.player_id)
                session.current_bid = auc.current_bid
                next_deadline = datetime.now(UTC) + timedelta(
                    seconds=session.pick_timer_seconds
                )
                session.pick_deadline = next_deadline

        await db.commit()
        self._schedule_timer(league.id, next_deadline)
        if schedule_next_lot:
            self._schedule_next_lot(league.id, NEXT_LOT_DELAY_SECONDS)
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
        await self.broadcast(league.id, payload)
        return payload

    async def nominate_next_lot(self, league_id: uuid.UUID) -> None:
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
                rules = league.rules or {}
                next_cand = self._pick_next_auction_candidate(
                    auc,
                    candidates,
                    order_mode=str(rules.get("auction_order", "overall")),
                    recycle_unsold=bool(rules.get("recycle_unsold_players", True)),
                )
                session.unsold_player_ids = list(auc.unsold_player_ids)
                session.passed_user_ids = []
                if next_cand is None:
                    session.nominated_player_id = None
                    session.status = DraftStatus.COMPLETED
                    session.pick_deadline = None
                    league.status = LeagueStatus.IN_SEASON
                    next_deadline = None
                else:
                    auc.server_nominate(next_cand)
                    session.nominated_player_id = uuid.UUID(next_cand.player_id)
                    session.current_bid = auc.current_bid
                    session.highest_bidder_team_id = None
                    next_deadline = datetime.now(UTC) + timedelta(
                        seconds=session.pick_timer_seconds
                    )
                    session.pick_deadline = next_deadline

                await db.commit()
                self._schedule_timer(league_id, next_deadline)
                payload = await self.serialize_state(db, league_id)

        await self.broadcast(league_id, payload)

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
