"""
Multi-tier cache:
  L1: in-memory LRU (cachetools)
  L2: NVMe disk cache (diskcache)
"""
import os
import logging
import numpy as np
import xxhash
from typing import Optional, Tuple
from cachetools import LRUCache
import threading
import diskcache

logger = logging.getLogger(__name__)


class AudioCache:
    """
    Two-tier audio cache.
    L1: LRU memory cache (fast, bounded by size_mb)
    L2: diskcache on disk (slower, larger)
    """

    def __init__(self, cache_dir: str, memory_size_mb: int = 512):
        os.makedirs(cache_dir, exist_ok=True)
        bytes_limit = memory_size_mb * 1024 * 1024
        # Each cache entry is ~(sample_rate * channels * duration * 4) bytes
        # Approximate max entries based on 2s stereo 44.1kHz = ~700KB
        max_entries = max(16, bytes_limit // (700 * 1024))
        self._l1: LRUCache = LRUCache(maxsize=max_entries)
        self._l1_lock = threading.Lock()
        self._l2 = diskcache.Cache(cache_dir, size_limit=5 * 1024 * 1024 * 1024)
        self._hits_l1 = 0
        self._hits_l2 = 0
        self._misses = 0

    def _key(self, job_id: str, stem_id: str, chunk_index: int, config_hash: str) -> str:
        return f"{job_id}:{stem_id}:{chunk_index}:{config_hash}"

    def get(self, job_id: str, stem_id: str, chunk_index: int,
            config_hash: str) -> Optional[Tuple[np.ndarray, int]]:
        key = self._key(job_id, stem_id, chunk_index, config_hash)

        # L1 check
        with self._l1_lock:
            if key in self._l1:
                self._hits_l1 += 1
                return self._l1[key]

        # L2 check
        entry = self._l2.get(key)
        if entry is not None:
            audio_bytes, sr, shape = entry
            audio = np.frombuffer(audio_bytes, dtype=np.float32).reshape(shape)
            # Promote to L1
            with self._l1_lock:
                self._l1[key] = (audio, sr)
            self._hits_l2 += 1
            return audio, sr

        self._misses += 1
        return None

    def put(self, job_id: str, stem_id: str, chunk_index: int,
            config_hash: str, audio: np.ndarray, sample_rate: int) -> None:
        key = self._key(job_id, stem_id, chunk_index, config_hash)
        audio = audio.astype(np.float32)

        # Store in L1
        with self._l1_lock:
            self._l1[key] = (audio, sample_rate)

        # Store in L2 (serialized)
        self._l2.set(key, (audio.tobytes(), sample_rate, audio.shape))

    def invalidate_stem(self, job_id: str, stem_id: str) -> None:
        """Invalidate all cache entries for a specific stem (after config change)."""
        prefix = f"{job_id}:{stem_id}:"
        with self._l1_lock:
            keys_to_del = [k for k in list(self._l1.keys()) if k.startswith(prefix)]
            for k in keys_to_del:
                del self._l1[k]
        # L2 lazy cleanup via iteration
        l2_keys = [k for k in self._l2.iterkeys() if isinstance(k, str) and k.startswith(prefix)]
        for k in l2_keys:
            self._l2.delete(k)
        logger.debug(f"[Cache] invalidated {len(keys_to_del)} L1 + {len(l2_keys)} L2 entries for {job_id}:{stem_id}")

    def stats(self) -> dict:
        total = self._hits_l1 + self._hits_l2 + self._misses
        hit_rate = (self._hits_l1 + self._hits_l2) / total if total > 0 else 0.0
        return {
            "hits_l1": self._hits_l1, "hits_l2": self._hits_l2,
            "misses": self._misses, "hit_rate": round(hit_rate, 3),
            "l1_size": len(self._l1), "l1_maxsize": self._l1.maxsize,
        }

    def close(self) -> None:
        self._l2.close()
