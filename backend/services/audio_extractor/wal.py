import os
import json
import time
import logging
import diskcache
from typing import Optional, List
from .models import ChunkSpec

logger = logging.getLogger(__name__)


class WriteAheadLog:
    """
    NVMe-backed write-ahead log for buffering chunks during backpressure.
    Uses diskcache (SQLite mmap) for durability and fast access.
    """

    def __init__(self, wal_path: str):
        self.wal_path = wal_path
        os.makedirs(wal_path, exist_ok=True)
        self._cache = diskcache.Cache(
            wal_path,
            size_limit=10 * 1024 * 1024 * 1024,  # 10GB max
            disk_min_file_size=0,
        )

    def _audio_key(self, job_id: str, chunk_index: int) -> str:
        return f"{job_id}:audio:{chunk_index}"

    def _meta_key(self, job_id: str, chunk_index: int) -> str:
        return f"{job_id}:meta:{chunk_index}"

    def write_chunk(
        self,
        job_id: str,
        chunk_index: int,
        audio_data: bytes,
        checksum: str,
        start_time_sec: float,
        duration_sec: float,
        sample_rate: int,
        channels: int,
    ) -> None:
        """Write a chunk to the WAL."""
        meta = {
            "chunk_index": chunk_index,
            "checksum": checksum,
            "start_time_sec": start_time_sec,
            "duration_sec": duration_sec,
            "sample_rate": sample_rate,
            "channels": channels,
            "written_at": time.time(),
        }
        self._cache.set(self._audio_key(job_id, chunk_index), audio_data)
        self._cache.set(self._meta_key(job_id, chunk_index), json.dumps(meta))
        logger.debug(f"[WAL] wrote chunk {chunk_index} for job {job_id} ({len(audio_data)} bytes)")

    def read_chunk(self, job_id: str, chunk_index: int) -> Optional[dict]:
        """Read a chunk from the WAL. Returns dict with audio_data + metadata."""
        audio_data = self._cache.get(self._audio_key(job_id, chunk_index))
        meta_str = self._cache.get(self._meta_key(job_id, chunk_index))

        if audio_data is None or meta_str is None:
            return None

        meta = json.loads(meta_str)
        meta["audio_data"] = audio_data
        return meta

    def delete_chunk(self, job_id: str, chunk_index: int) -> None:
        """Delete a chunk after successful ACK (GC)."""
        self._cache.delete(self._audio_key(job_id, chunk_index))
        self._cache.delete(self._meta_key(job_id, chunk_index))
        logger.debug(f"[WAL] GC chunk {chunk_index} for job {job_id}")

    def list_pending_chunks(self, job_id: str) -> List[int]:
        """List all chunk indexes pending in WAL for a job."""
        prefix = f"{job_id}:audio:"
        pending = []
        for key in self._cache.iterkeys():
            if isinstance(key, str) and key.startswith(prefix):
                try:
                    idx = int(key[len(prefix):])
                    pending.append(idx)
                except ValueError:
                    pass
        return sorted(pending)

    def cleanup_job(self, job_id: str) -> None:
        """Remove all WAL entries for a job."""
        keys_to_delete = [
            k for k in self._cache.iterkeys()
            if isinstance(k, str) and k.startswith(f"{job_id}:")
        ]
        for k in keys_to_delete:
            self._cache.delete(k)
        logger.info(f"[WAL] cleaned up job {job_id} ({len(keys_to_delete)} entries)")

    def close(self) -> None:
        self._cache.close()
