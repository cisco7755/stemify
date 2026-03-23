"""
Subscribes to Redis pub/sub channels to receive chunk_ready events
from Separator and Vocal Separator. Feeds barriers.
"""
import asyncio
import json
import logging
from typing import Callable, Optional
import redis.asyncio as aioredis

logger = logging.getLogger(__name__)


class ChunkReadySubscriber:

    def __init__(self, redis_url: str, on_chunk_ready: Callable):
        self.redis_url = redis_url
        self.on_chunk_ready = on_chunk_ready
        self._redis: Optional[aioredis.Redis] = None
        self._pubsub = None
        self._running = False

    async def connect(self) -> None:
        self._redis = await aioredis.from_url(self.redis_url, decode_responses=True)

    async def subscribe_to_job(self, job_id: str) -> None:
        """Subscribe to chunk_ready events for a specific job."""
        if not self._redis:
            return
        if self._pubsub is None:
            self._pubsub = self._redis.pubsub()

        channels = [
            f"separator:events:{job_id}",
            f"vocalsep:events:{job_id}",
        ]
        await self._pubsub.subscribe(*channels)
        logger.info(f"[Subscriber] subscribed to events for job {job_id}")

    async def listen(self) -> None:
        """Main listen loop. Calls on_chunk_ready for each event."""
        if not self._pubsub:
            return
        self._running = True
        try:
            async for message in self._pubsub.listen():
                if not self._running:
                    break
                if message["type"] != "message":
                    continue
                try:
                    event = json.loads(message["data"])
                    if event.get("event_type") == "chunk_ready":
                        await self.on_chunk_ready(event)
                except Exception as e:
                    logger.warning(f"[Subscriber] event parse error: {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[Subscriber] listen error: {e}")

    async def stop(self) -> None:
        self._running = False
        if self._pubsub:
            await self._pubsub.unsubscribe()
        if self._redis:
            await self._redis.aclose()
