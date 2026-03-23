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

    async def connect(self):
        self._redis = await aioredis.from_url(self.redis_url, decode_responses=True)

    async def close(self):
        if self._redis:
            await self._redis.aclose()

    async def save(self, job_id: str, last_chunk: int, config_hash: str) -> None:
        if not self._redis:
            return
        data = {"job_id": job_id, "last_processed_chunk": last_chunk,
                "config_hash": config_hash, "timestamp": time.time()}
        await self._redis.setex(
            f"vocalsep:job:{job_id}:checkpoint", CHECKPOINT_TTL, json.dumps(data)
        )

    async def load(self, job_id: str) -> Optional[dict]:
        if not self._redis:
            return None
        raw = await self._redis.get(f"vocalsep:job:{job_id}:checkpoint")
        return json.loads(raw) if raw else None

    async def publish_chunk_ready(self, job_id: str, vocal_part: str,
                                   chunk_index: int, ref: str,
                                   checksum: str, is_last: bool) -> None:
        if not self._redis:
            return
        event = {
            "event_type": "chunk_ready",
            "service": "vocal_separator",
            "job_id": job_id,
            "stem_id": f"vocals_{vocal_part}",
            "chunk_index": chunk_index,
            "storage_ref": ref,
            "checksum": checksum,
            "is_last": is_last,
            "timestamp": time.time(),
        }
        await self._redis.publish(f"vocalsep:events:{job_id}", json.dumps(event))
        # Also publish to the main orchestrator channel
        await self._redis.publish(f"separator:events:{job_id}", json.dumps(event))
