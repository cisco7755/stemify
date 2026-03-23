"""
checkpoint.py
-------------
Redis-backed checkpoint manager for the Exporter service.

Saves render progress every N chunks so that a crashed render can be
resumed from the last checkpoint rather than starting over.

Key schema:
  exporter:checkpoint:{render_id}  →  JSON { last_chunk, chunk_paths, status }
  exporter:lock:{render_id}        →  Redis SET NX (distributed lock)
"""
import json
import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class ExporterCheckpoint:
    def __init__(self, redis_client):
        self.redis = redis_client

    def _key(self, render_id: str) -> str:
        return f"exporter:checkpoint:{render_id}"

    async def save(
        self,
        render_id:   str,
        last_chunk:  int,
        chunk_paths: List[str],
        status:      str = "running",
        extra:       Optional[Dict[str, Any]] = None,
    ) -> None:
        payload = {
            "render_id":   render_id,
            "last_chunk":  last_chunk,
            "chunk_paths": chunk_paths,
            "status":      status,
            "saved_at":    time.time(),
            **(extra or {}),
        }
        await self.redis.set(
            self._key(render_id),
            json.dumps(payload),
            ex=86400 * 7,   # 7-day TTL
        )
        logger.debug("[Checkpoint] saved render=%s chunk=%d", render_id, last_chunk)

    async def load(self, render_id: str) -> Optional[Dict[str, Any]]:
        raw = await self.redis.get(self._key(render_id))
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("[Checkpoint] corrupt checkpoint for render=%s", render_id)
            return None

    async def delete(self, render_id: str) -> None:
        await self.redis.delete(self._key(render_id))

    async def mark_completed(self, render_id: str, output_path: str) -> None:
        data = await self.load(render_id) or {}
        data["status"]      = "completed"
        data["output_path"] = output_path
        data["completed_at"] = time.time()
        await self.redis.set(
            self._key(render_id),
            json.dumps(data),
            ex=86400 * 7,
        )

    async def mark_failed(self, render_id: str, error: str) -> None:
        data = await self.load(render_id) or {}
        data["status"] = "failed"
        data["error"]  = error
        await self.redis.set(
            self._key(render_id),
            json.dumps(data),
            ex=3600,
        )


# ── Distributed render lock (prevents duplicate concurrent renders) ───────────

async def acquire_render_lock(redis, render_id: str, ttl: int = 3600) -> bool:
    """SET NX lock for this render_id.  Returns True if acquired."""
    key = f"exporter:lock:{render_id}"
    acquired = await redis.set(key, "1", nx=True, ex=ttl)
    return bool(acquired)


async def release_render_lock(redis, render_id: str) -> None:
    await redis.delete(f"exporter:lock:{render_id}")
