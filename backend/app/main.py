import asyncio
import logging
import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes import auth, draft, leagues, players, season, transactions
from app.api.routes.season import season_scheduler_loop
from app.core.config import get_settings
from app.core.database import async_session_maker, get_db, wait_for_db
from app.core.redis import close_redis
from app.draft.manager import draft_manager
from app.models.player import RatingSnapshot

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
    try:
        async with async_session_maker() as db:
            snaps = (await db.scalars(select(RatingSnapshot.format).distinct())).all()
            logger.info("Available rating snapshots at startup: %s", [s.value for s in snaps])
    except Exception as exc:
        logger.warning("Could not query rating snapshots at startup: %s", exc)
    draft_manager.start_bus_listener()
    await draft_manager.recover_active_timers()
    scheduler_task = asyncio.create_task(season_scheduler_loop())
    yield
    scheduler_task.cancel()
    await draft_manager.stop_bus_listener()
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


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    headers: dict[str, str] = {}
    origin = request.headers.get("origin")
    if origin and (
        origin in settings.cors_origins_list or re.match(CORS_ORIGIN_REGEX, origin)
    ):
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Vary"] = "Origin"
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": f"{type(exc).__name__}: {exc}"},
        headers=headers,
    )


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    try:
        await db.execute(text("SELECT 1"))
        snaps = (await db.scalars(select(RatingSnapshot.format).distinct())).all()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return {
        "status": "ok",
        "database": "ok",
        "snapshots": sorted(s.value for s in snaps),
    }
