import json
import time
import logging
from typing import Optional, List
import redis.asyncio as aioredis
from .models import CheckpointData, JobState, JobStatus

logger = logging.getLogger(__name__)

CHECKPOINT_TTL = 86400 * 3  # 3 days


class CheckpointManager:
    """Persists job progress to Redis for crash recovery."""

    def __init__(self, redis_url: str):
        self.redis_url = redis_url
        self._redis: Optional[aioredis.Redis] = None

    async def connect(self) -> None:
        self._redis = await aioredis.from_url(self.redis_url, decode_responses=True)

    async def close(self) -> None:
        if self._redis:
            await self._redis.aclose()

    def _key(self, job_id: str) -> str:
        return f"extractor:job:{job_id}:checkpoint"

    def _emitted_key(self, job_id: str, chunk_index: int) -> str:
        return f"extractor:emitted:{job_id}:{chunk_index}"

    async def save(self, state: JobState, config_hash: str, bytes_processed: int, decode_position_ms: float) -> None:
        """Save checkpoint to Redis."""
        if not self._redis:
            logger.debug("[Checkpoint] Redis not connected, skipping save")
            return
        data = {
            "job_id": state.job_id,
            "last_emitted_chunk": state.last_emitted_chunk,
            "last_acked_chunk": state.last_acked_chunk,
            "wal_chunks": state.wal_chunks,
            "config_hash": config_hash,
            "start_time": state.created_at,
            "last_update": time.time(),
            "chunks_emitted": state.last_emitted_chunk + 1,
            "bytes_processed": bytes_processed,
            "decode_position_ms": decode_position_ms,
        }
        await self._redis.setex(self._key(state.job_id), CHECKPOINT_TTL, json.dumps(data))
        logger.debug(f"[Checkpoint] saved job {state.job_id} at chunk {state.last_emitted_chunk}")

    async def load(self, job_id: str) -> Optional[CheckpointData]:
        """Load checkpoint from Redis. Returns None if not found."""
        if not self._redis:
            return None
        raw = await self._redis.get(self._key(job_id))
        if not raw:
            return None
        data = json.loads(raw)
        return CheckpointData(
            job_id=data["job_id"],
            last_emitted_chunk=data["last_emitted_chunk"],
            last_acked_chunk=data["last_acked_chunk"],
            wal_chunks=data.get("wal_chunks", []),
            config_hash=data.get("config_hash", ""),
            chunks_emitted=data.get("chunks_emitted", 0),
            bytes_processed=data.get("bytes_processed", 0),
            decode_position_ms=data.get("decode_position_ms", 0.0),
        )

    async def mark_emitted(self, job_id: str, chunk_index: int, checksum: str) -> bool:
        """
        Idempotency check: returns False if already emitted with same checksum.
        Returns True if should emit.
        """
        if not self._redis:
            return True
        key = self._emitted_key(job_id, chunk_index)
        stored = await self._redis.get(key)
        if stored:
            if stored == checksum:
                logger.debug(f"[Checkpoint] chunk {chunk_index} already emitted (same checksum), skipping")
                return False
            else:
                logger.warning(f"[Checkpoint] chunk {chunk_index} checksum mismatch, re-emitting")
                return True
        await self._redis.setex(key, CHECKPOINT_TTL, checksum)
        return True

    async def delete(self, job_id: str) -> None:
        """Remove checkpoint for completed/failed job."""
        if not self._redis:
            return
        await self._redis.delete(self._key(job_id))
