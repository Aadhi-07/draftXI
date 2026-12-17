import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any

from app.core.redis import get_redis

logger = logging.getLogger(__name__)


class RedisRoomBus:
    """Pub/sub broadcaster and distributed room lock backed by Redis with local fallback."""

    def __init__(self) -> None:
        self._local_locks: dict[str, asyncio.Lock] = {}
        self._listener_task: asyncio.Task[None] | None = None

    def _get_local_lock(self, key: str) -> asyncio.Lock:
        if key not in self._local_locks:
            self._local_locks[key] = asyncio.Lock()
        return self._local_locks[key]

    @asynccontextmanager
    async def room_lock(self, league_id: uuid.UUID, timeout: float = 10.0) -> AsyncIterator[None]:
        key = f"draftxi:lock:{league_id}"
        local_lock = self._get_local_lock(key)
        async with local_lock:
            redis_lock = None
            try:
                client = get_redis()
                redis_lock = client.lock(key, timeout=timeout, blocking_timeout=5.0)
                acquired = await redis_lock.acquire()
                if not acquired:
                    raise TimeoutError("Could not acquire distributed room lock")
            except Exception as exc:
                if isinstance(exc, TimeoutError):
                    raise
                # Redis unavailable (e.g. unit tests without Redis): local lock still serializes
                redis_lock = None
            try:
                yield
            finally:
                if redis_lock is not None:
                    try:
                        await redis_lock.release()
                    except Exception:
                        pass

    async def publish(self, league_id: uuid.UUID, payload: dict[str, Any]) -> bool:
        """Publish payload to Redis pub/sub. Returns True if published via Redis."""
        try:
            client = get_redis()
            channel = f"draftxi:room:{league_id}"
            await client.publish(channel, json.dumps(payload))
            return True
        except Exception:
            return False

    def start_listener(
        self, on_message: Callable[[uuid.UUID, dict[str, Any]], Coroutine[Any, Any, None]]
    ) -> None:
        if self._listener_task is not None and not self._listener_task.done():
            return

        async def _listen() -> None:
            while True:
                try:
                    client = get_redis()
                    pubsub = client.pubsub()
                    await pubsub.psubscribe("draftxi:room:*")
                    async for msg in pubsub.listen():
                        if msg.get("type") != "pmessage":
                            continue
                        channel = str(msg.get("channel", ""))
                        league_str = channel.rsplit(":", 1)[-1]
                        try:
                            lid = uuid.UUID(league_str)
                            data = json.loads(msg["data"])
                            await on_message(lid, data)
                        except Exception:
                            continue
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.debug("Redis pub/sub listener unavailable (%s); retrying in 5s", exc)
                    await asyncio.sleep(5)

        self._listener_task = asyncio.create_task(_listen())

    async def stop_listener(self) -> None:
        if self._listener_task is not None and not self._listener_task.done():
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
            self._listener_task = None
