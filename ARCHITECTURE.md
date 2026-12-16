# DraftXI Architecture

## Core Principles

1. **Server-Authoritative:** Clients only send intents (e.g., `create_league`, `join_league`, `pick_player`, `set_lineup`). The FastAPI backend owns all state, validation, timers, and simulation.
2. **Deterministic Simulation:** Match simulations (Phase 3+) use an explicit seeded RNG (`seed` stored per match) so every match is reproducible and replayable.
3. **Format-Specific Ratings:** Players have separate attribute ratings per format (`T20`, `ODI`, `TEST`) derived from ball-by-ball data, with role-weighted overall formulas stored in config.
4. **Swappable Player Metadata:** Canonical player IDs are decoupled from external IDs (`player_external_ids`) and metadata sources so player metadata CSVs/sources can be swapped without breaking league history.

## Services (`docker-compose.yml`)

| Service    | Purpose                                         | Port |
| ---------- | ----------------------------------------------- | ---- |
| `postgres` | Primary relational database (PostgreSQL 16)     | 5432 |
| `redis`    | Ephemeral state, pub/sub, draft timers (Redis 7)| 6379 |
| `backend`  | FastAPI REST + WebSocket server                 | 8000 |
| `frontend` | React + TypeScript + Tailwind (Vite dev server) | 5173 |

## Implemented Modules

- `backend/app/sim/`: Standalone seeded ball-by-ball simulation engines for `T20` ([t20.py](file:///z:/draftXI/backend/app/sim/t20.py)), `ODI` ([odi.py](file:///z:/draftXI/backend/app/sim/odi.py)), and `TEST` ([test.py](file:///z:/draftXI/backend/app/sim/test.py)).
- `backend/app/draft/`: Server-authoritative [SnakeDraftState](file:///z:/draftXI/backend/app/draft/state_machine.py), [AuctionDraftState](file:///z:/draftXI/backend/app/draft/auction_state_machine.py), and WebSocket [DraftRoomManager](file:///z:/draftXI/backend/app/draft/manager.py).
- `backend/app/services/season_service.py` & `backend/app/api/routes/transactions.py`: Round-robin + playoffs, NRR standings, lineup locking, scheduled sim loop, trades, and waiver claims.
- `data_pipeline/`: Cricsheet ingest, context-adjusted empirical Bayes shrinkage, within-role 0–99 percentiles + raw stats, and PostgreSQL snapshot loader.
