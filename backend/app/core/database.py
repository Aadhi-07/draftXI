import asyncio
import logging
from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings, mask_database_url

logger = logging.getLogger(__name__)

settings = get_settings()

engine = create_async_engine(settings.DATABASE_URL, echo=False, pool_pre_ping=True)
async_session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def wait_for_db(max_attempts: int = 5, backoff_seconds: float = 2.0) -> None:
    """Retry connecting to the database on startup so a slow Postgres boot doesn't crash."""
    masked = mask_database_url(settings.DATABASE_URL)
    for attempt in range(1, max_attempts + 1):
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return
        except Exception as exc:
            if attempt == max_attempts:
                logger.error("Database connection failed after %d attempts (%s): %s", attempt, masked, exc)
                raise
            logger.warning(
                "Database not ready (attempt %d/%d, target=%s); retrying in %.1fs...",
                attempt,
                max_attempts,
                masked,
                backoff_seconds,
            )
            await asyncio.sleep(backoff_seconds)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        yield session
