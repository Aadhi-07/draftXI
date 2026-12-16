# DraftXI

A multiplayer cricket draft & simulation game. Players draft real cricketers into squads, set lineups, and compete in leagues with server-authoritative, seeded ball-by-ball simulation across T20, ODI, and Test formats.

> **Disclaimer:** DraftXI is an independent project and is **not affiliated** with, endorsed by, or connected to the ICC, BCCI, IPL, any cricket board, or any franchise.
>
> **Data Attribution:** Ball-by-ball match data and player registers are derived from [Cricsheet](https://cricsheet.org/) under the [Open Data Commons Attribution License (ODC-By)](https://opendatacommons.org/licenses/by/1-0/).

## Tech Stack

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL 16, Redis 7, WebSockets
- **Frontend:** React, TypeScript, Vite, Tailwind CSS
- **Data Jobs:** Python + pandas (Phase 2+)
- **Local Dev:** Docker Compose

## Quick Start (Docker Compose)

1. Copy the example environment file:
   ```bash
   cp .env.example .env
   ```
2. Start all services:
   ```bash
   docker compose up --build
   ```
3. Run database migrations (in another terminal, or automatically via backend entrypoint):
   ```bash
   docker compose exec backend alembic upgrade head
   ```
4. Open the app:
   - Frontend: http://localhost:5173
   - Backend API docs: http://localhost:8000/docs

## Running Backend Tests

```bash
docker compose exec backend pytest
```

## Project Phases (All Implemented)

- **Phase 1:** Repo, Docker Compose, DB schema & migrations, Auth (JWT), Create/Join League & Lobby.
- **Phase 2:** Cricsheet data pipeline & format-specific player ratings (0–99 within-role percentiles + raw stats).
- **Phase 3:** Standalone seeded T20 match simulation engine + calibration tests.
- **Phase 4:** Live snake draft room (WebSockets, timer, auto-pick, role-minimum guard, chat).
- **Phase 5:** League season (round-robin + playoffs, lineups, scheduled sim, NRR standings, live feed).
- **Phase 6:** ODI & Test ratings (`bowl_stamina`) and simulation engines (50-over quotas; 4-innings Test with pitch wear & draws).
- **Phase 7:** Auction draft state machine (`AuctionDraftState`), trades, waivers/free-agent claims, and UI/docs polish.

## Running Data Pipeline

```bash
docker compose --profile jobs run --rm data_pipeline python -m pipeline.ingest_cricsheet --format T20
docker compose --profile jobs run --rm data_pipeline python -m pipeline.compute_ratings --format T20
docker compose --profile jobs run --rm data_pipeline python -m pipeline.load_to_db --format T20
docker compose --profile jobs run --rm data_pipeline python -m pipeline.sanity_check --format ALL --top 10
```
