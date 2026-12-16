import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import auth, draft, leagues, players, season, transactions
from app.api.routes.season import season_scheduler_loop
from app.core.config import get_settings
from app.core.redis import close_redis

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    scheduler_task = asyncio.create_task(season_scheduler_loop())
    yield
    scheduler_task.cancel()
    await close_redis()


app = FastAPI(title=settings.APP_NAME, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(leagues.router)
app.include_router(players.router)
app.include_router(draft.router)
app.include_router(season.router)
app.include_router(transactions.router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
