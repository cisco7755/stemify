import json
import time
import logging
from typing import Optional
import redis.asyncio as aioredis

logger = logging.getLogger(__name__)
CHECKPOINT_TTL = 86400 * 3


class CheckpointManager:
    def __init__(self, redis_url: str):
        self.redis_url = redis_url
        self._redis: Optional[aioredis.Redis] = None
        self._available = False

    async def connect(self):
        try:
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            await self._redis.ping()
            self._available = True
            logger.info("[Checkpoint] Redis connected at %s", self.redis_url)
        except Exception as e:
            logger.warning("[Checkpoint] Redis unavailable (%s) — checkpointing disabled", e)
            self._redis = None
            self._available = False

    async def close(self):
        if self._redis:
            try:
                await self._redis.aclose()
            except Exception:
                pass

    async def save(self, job_id: str, last_chunk: int, config_hash: str) -> None:
        if not self._available or not self._redis:
            return
        try:
            data = {"job_id": job_id, "last_processed_chunk": last_chunk,
                    "config_hash": config_hash, "timestamp": time.time()}
            await self._redis.setex(f"separator:job:{job_id}:checkpoint",
                                    CHECKPOINT_TTL, json.dumps(data))
        except Exception as e:
            logger.debug("[Checkpoint] save failed: %s", e)

    async def load(self, job_id: str) -> Optional[dict]:
        if not self._available or not self._redis:
            return None
        try:
            raw = await self._redis.get(f"separator:job:{job_id}:checkpoint")
            return json.loads(raw) if raw else None
        except Exception:
            return None

    async def publish_chunk_ready(self, job_id: str, stem_id: str, chunk_index: int,
                                   ref: str, checksum: str, is_last: bool) -> None:
        if not self._available or not self._redis:
            return
        try:
            event = {"event_type": "chunk_ready", "job_id": job_id, "stem_id": stem_id,
                     "chunk_index": chunk_index, "storage_ref": ref, "checksum": checksum,
                     "is_last": is_last, "timestamp": time.time()}
            await self._redis.publish(f"separator:events:{job_id}", json.dumps(event))
        except Exception as e:
            logger.debug("[Checkpoint] publish failed: %s", e)
