import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.draft import DraftPick, DraftSession, DraftStatus
from app.models.league import League, LeagueStatus, LeagueTeam, MatchFormat
from app.models.player import Player, PlayerRating, RatingSnapshot
from app.models.season import Fixture, FixtureStage, FixtureStatus, Lineup, Season, SeasonStatus
from app.models.user import User
from app.services.season_service import lock_fixture_lineups, simulate_fixture_and_advance


@pytest.fixture
async def lineup_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    async with session_maker() as db:
        u1 = User(id=uuid.uuid4(), email="a@example.com", username="user_a", password_hash="x")
        u2 = User(id=uuid.uuid4(), email="b@example.com", username="user_b", password_hash="x")
        db.add_all([u1, u2])

        league = League(
            id=uuid.uuid4(),
            name="Lineup League",
            invite_code="LNUP1234",
            commissioner_id=u1.id,
            format=MatchFormat.T20,
            status=LeagueStatus.IN_SEASON,
            max_teams=4,
            rules={"squad_size": 15, "lineup_lock_minutes": 10},
        )
        db.add(league)
        await db.flush()

        t1 = LeagueTeam(id=uuid.uuid4(), league_id=league.id, user_id=u1.id, team_name="Team A")
        t2 = LeagueTeam(id=uuid.uuid4(), league_id=league.id, user_id=u2.id, team_name="Team B")
        db.add_all([t1, t2])

        snap = RatingSnapshot(id=uuid.uuid4(), label="T20-ln", format=MatchFormat.T20)
        db.add(snap)
        await db.flush()

        sess = DraftSession(
            id=uuid.uuid4(),
            league_id=league.id,
            snapshot_id=snap.id,
            status=DraftStatus.COMPLETED,
            current_pick_number=31,
            total_picks=30,
        )
        db.add(sess)
        await db.flush()

        # Give each team 12 players: 1 wk, 5 pace, 6 middle_order
        team_players: dict[uuid.UUID, list[tuple[str, str]]] = {t1.id: [], t2.id: []}
        roles = ["wk"] + ["pace"] * 5 + ["middle_order"] * 6
        pick_num = 1
        for tid in (t1.id, t2.id):
            for idx, r in enumerate(roles):
                p = Player(
                    id=uuid.uuid4(),
                    name=f"{'A' if tid == t1.id else 'B'}_{r}_{idx}",
                    primary_role=r,
                    bowling_type="pace" if r == "pace" else "none",
                )
                db.add(p)
                await db.flush()
                db.add(
                    PlayerRating(
                        snapshot_id=snap.id,
                        player_id=p.id,
                        format=MatchFormat.T20,
                        bowling_type="pace" if r == "pace" else "none",
                        bowl_wicket_taking=75 if r == "pace" else 20,
                        bowl_control=75 if r == "pace" else 20,
                        keeping=80 if r == "wk" else 0,
                        overall_by_role={r: 80 - idx},
                        primary_overall=80 - idx,
                    )
                )
                db.add(
                    DraftPick(
                        session_id=sess.id,
                        pick_number=pick_num,
                        round_number=1,
                        team_id=tid,
                        player_id=p.id,
                    )
                )
                pick_num += 1
                team_players[tid].append((str(p.id), r))

        season = Season(id=uuid.uuid4(), league_id=league.id, status=SeasonStatus.ROUND_ROBIN)
        db.add(season)
        await db.flush()

        now = datetime.now(UTC)
        fixture = Fixture(
            id=uuid.uuid4(),
            season_id=season.id,
            round_number=1,
            stage=FixtureStage.LEAGUE,
            home_team_id=t1.id,
            away_team_id=t2.id,
            pitch_type="flat",
            scheduled_at=now + timedelta(minutes=20),
            lineup_lock_at=now + timedelta(minutes=10),
            status=FixtureStatus.SCHEDULED,
            seed=42,
        )
        db.add(fixture)
        await db.commit()

        yield {
            "session_maker": session_maker,
            "league_id": league.id,
            "fixture_id": fixture.id,
            "u1": u1,
            "u2": u2,
            "t1_id": t1.id,
            "t2_id": t2.id,
            "p1": team_players[t1.id],
            "p2": team_players[t2.id],
            "tok1": create_access_token(str(u1.id)),
            "tok2": create_access_token(str(u2.id)),
        }

    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_lineup_privacy_before_and_after_lock(lineup_env) -> None:
    lid = lineup_env["league_id"]
    fid = lineup_env["fixture_id"]
    u2 = lineup_env["u2"]
    tok1 = lineup_env["tok1"]
    p1 = [pid for pid, _ in lineup_env["p1"][:11]]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # User A cannot read User B's lineup before lock
        res = await client.get(
            f"/api/leagues/{lid}/matches/{fid}/lineup?user_id={u2.id}",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert res.status_code == 403

        # User A cannot write User B's lineup
        res_put = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "user_id": str(u2.id),
                "playing_xi": p1,
                "captain_id": p1[0],
                "vice_captain_id": p1[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert res_put.status_code == 403

        # Lock lineups -> now User A can see User B's lineup
        async with lineup_env["session_maker"]() as db:
            await lock_fixture_lineups(db, fid)

        res_after = await client.get(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert res_after.status_code == 200
        body = res_after.json()
        assert body["is_locked"] is True
        assert body["opponent_lineup"] is not None
        assert len(body["opponent_lineup"]["playing_xi"]) == 11


@pytest.mark.asyncio
async def test_invalid_lineups_rejected(lineup_env) -> None:
    lid = lineup_env["league_id"]
    fid = lineup_env["fixture_id"]
    tok1 = lineup_env["tok1"]
    p1_all = lineup_env["p1"]  # 12 players: [wk, pace*5, middle*6]
    p2_all = lineup_env["p2"]
    valid_xi = [pid for pid, _ in p1_all[:11]]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. 10 players
        r10 = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": valid_xi[:10],
                "captain_id": valid_xi[0],
                "vice_captain_id": valid_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert r10.status_code == 422

        # 2. No WK (drop index 0 wk, use index 11 middle_order)
        no_wk_xi = [pid for pid, _ in p1_all[1:12]]
        rnw = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": no_wk_xi,
                "captain_id": no_wk_xi[0],
                "vice_captain_id": no_wk_xi[1],
                "bowler_indices": [0, 1, 2, 3, 4],
            },
        )
        assert rnw.status_code == 422
        assert "wicketkeeper" in rnw.json()["detail"]["errors"]

        # 3. Player from another team
        other_xi = valid_xi[:10] + [p2_all[0][0]]
        rot = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": other_xi,
                "captain_id": other_xi[0],
                "vice_captain_id": other_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert rot.status_code == 422

        # 4. Duplicate player
        dup_xi = valid_xi[:10] + [valid_xi[0]]
        rdup = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": dup_xi,
                "captain_id": dup_xi[0],
                "vice_captain_id": dup_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert rdup.status_code == 422

        # 5. Captain not in XI
        rcap = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": valid_xi,
                "captain_id": p1_all[11][0],
                "vice_captain_id": valid_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert rcap.status_code == 422
        assert "captain_id" in rcap.json()["detail"]["errors"]


@pytest.mark.asyncio
async def test_saving_after_lock_returns_409_and_missing_not_auto_filled(lineup_env) -> None:
    lid = lineup_env["league_id"]
    fid = lineup_env["fixture_id"]
    tok1 = lineup_env["tok1"]
    valid_xi = [pid for pid, _ in lineup_env["p1"][:11]]

    # Expire lineup_lock_at and run lock_fixture_lineups -> must NOT auto-fill
    async with lineup_env["session_maker"]() as db:
        fx = await db.get(Fixture, fid)
        assert fx is not None
        fx.lineup_lock_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()
        _, home_l, away_l, newly_locked = await lock_fixture_lineups(db, fid)
        assert newly_locked is False
        assert home_l is None
        assert away_l is None

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": valid_xi,
                "captain_id": valid_xi[0],
                "vice_captain_id": valid_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert res.status_code == 409


@pytest.mark.asyncio
async def test_missing_lineup_forfeit_and_both_missing_void(lineup_env) -> None:
    lid = lineup_env["league_id"]
    fid = lineup_env["fixture_id"]
    tok1 = lineup_env["tok1"]
    t1 = lineup_env["t1"]
    valid_xi = [pid for pid, _ in lineup_env["p1"][:11]]

    # Both missing at lock -> void match (0 points each)
    async with lineup_env["session_maker"]() as db:
        fx = await db.get(Fixture, fid)
        assert fx is not None
        fx.lineup_lock_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()
        await lock_fixture_lineups(db, fid)
        done_fx = await simulate_fixture_and_advance(db, fid)
        assert done_fx.winner_team_id is None
        assert done_fx.scorecard and done_fx.scorecard.get("void") is True

        # Reset fixture to SCHEDULED and test 1 saved lineup vs 1 missing -> forfeit win for t1
        done_fx.status = FixtureStatus.SCHEDULED
        done_fx.winner_team_id = None
        done_fx.scorecard = None
        done_fx.result_summary = None
        done_fx.lineup_lock_at = datetime.now(UTC) + timedelta(minutes=10)
        await db.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": valid_xi,
                "captain_id": valid_xi[0],
                "vice_captain_id": valid_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert res.status_code == 200

    async with lineup_env["session_maker"]() as db:
        fx = await db.get(Fixture, fid)
        assert fx is not None
        fx.lineup_lock_at = datetime.now(UTC) - timedelta(seconds=5)
        await db.commit()
        await lock_fixture_lineups(db, fid)
        done_fx = await simulate_fixture_and_advance(db, fid)
        assert done_fx.winner_team_id == t1
        assert done_fx.scorecard and done_fx.scorecard.get("forfeit") is True


@pytest.mark.asyncio
async def test_commissioner_override_extends_lock_and_logs_audit(lineup_env) -> None:
    lid = lineup_env["league_id"]
    fid = lineup_env["fixture_id"]
    tok1 = lineup_env["tok1"]
    valid_xi = [pid for pid, _ in lineup_env["p1"][:11]]

    async with lineup_env["session_maker"]() as db:
        fx = await db.get(Fixture, fid)
        assert fx is not None
        fx.lineup_lock_at = datetime.now(UTC) - timedelta(seconds=10)
        await db.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ov = await client.post(
            f"/api/leagues/{lid}/matches/{fid}/lineup-lock-override",
            headers={"Authorization": f"Bearer {tok1}"},
            json={"extend_minutes": 15},
        )
        assert ov.status_code == 200

        res = await client.put(
            f"/api/leagues/{lid}/matches/{fid}/lineup",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "playing_xi": valid_xi,
                "captain_id": valid_xi[0],
                "vice_captain_id": valid_xi[1],
                "bowler_indices": [1, 2, 3, 4, 5],
            },
        )
        assert res.status_code == 200

        logs = await client.get(
            f"/api/leagues/{lid}/audit-logs",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert logs.status_code == 200
        assert any(l["action"] == "LINEUP_LOCK_OVERRIDE" for l in logs.json())
