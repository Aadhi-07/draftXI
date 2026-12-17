import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes import auth, draft, leagues, players, season, transactions
from app.api.routes.season import season_scheduler_loop
from app.core.config import get_settings
from app.core.database import get_db, wait_for_db
from app.core.redis import close_redis

logger = logging.getLogger(__name__)

CORS_ORIGIN_REGEX = r"https://draft-11-.*-aadhithiyas-projects\.vercel\.app"

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info(
        "Configured CORS allow_origins=%s allow_origin_regex=%s",
        settings.cors_origins_list,
        CORS_ORIGIN_REGEX,
    )
    await wait_for_db()
    scheduler_task = asyncio.create_task(season_scheduler_loop())
    yield
    scheduler_task.cancel()
    await close_redis()


app = FastAPI(title=settings.APP_NAME, version="0.1.0", lifespan=lifespan)

# Outermost middleware so error responses also carry CORS headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=CORS_ORIGIN_REGEX,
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
async def health(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return {"status": "ok", "database": "ok"}
