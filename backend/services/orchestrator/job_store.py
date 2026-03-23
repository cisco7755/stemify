"""
job_store.py  —  In-memory + Redis job state for the Orchestrator.

Adds per-chunk stem tracking: as each 30-second segment completes,
add_stem_chunk() is called and chunk-watchers are notified immediately
so the frontend can start streaming playback before the job is COMPLETED.
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PENDING   = "PENDING"
RUNNING   = "RUNNING"
COMPLETED = "COMPLETED"
FAILED    = "FAILED"
CANCELLED = "CANCELLED"


@dataclass
class StemEntry:
    stem_id:     str
    storage_ref: str
    chunk_count: int = 0
    duration_ms: int = 0


@dataclass
class JobRecord:
    job_id:         str
    file_path:      str
    demucs_model:   str
    vocal_split:    bool
    drum_split:     bool
    expected_stems: List[str]
    status:         str   = PENDING
    progress:       float = 0.0
    message:        str   = ""
    stems:          List[StemEntry] = field(default_factory=list)
    error:          str   = ""
    created_at:     int   = field(default_factory=lambda: int(time.time() * 1000))
    updated_at:     int   = field(default_factory=lambda: int(time.time() * 1000))

    # Streaming: per-chunk availability (in-memory only, not persisted to Redis)
    stem_chunk_refs: Dict[str, List[dict]] = field(default_factory=dict)

    # In-memory only
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def streaming_stems(self) -> List[dict]:
        """Returns stems available for streaming (may be partial while RUNNING)."""
        result = []
        for stem_id, chunks in self.stem_chunk_refs.items():
            if chunks:
                result.append({
                    "stem_id":        stem_id,
                    "chunks_ready":   len(chunks),
                    "total_duration": sum(c["duration_sec"] for c in chunks),
                    "storage_ref":    chunks[0]["storage_ref"],
                })
        return result

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id":         self.job_id,
            "file_path":      self.file_path,
            "demucs_model":   self.demucs_model,
            "vocal_split":    self.vocal_split,
            "drum_split":     self.drum_split,
            "expected_stems": self.expected_stems,
            "status":         self.status,
            "progress":       self.progress,
            "message":        self.message,
            "stems":          [asdict(s) for s in self.stems] or self.streaming_stems(),
            "error":          self.error,
            "created_at":     self.created_at,
            "updated_at":     self.updated_at,
        }


class JobStore:
    def __init__(self, redis_client):
        self._redis   = redis_client
        self._jobs:   Dict[str, JobRecord] = {}
        self._lock    = asyncio.Lock()
        self._watchers:       Dict[str, List[asyncio.Queue]] = {}
        self._chunk_watchers: Dict[str, List[asyncio.Queue]] = {}

    def _redis_key(self, job_id: str) -> str:
        return f"orch:job:{job_id}"

    # ── CRUD ──────────────────────────────────────────────────────────────────

    async def create(self, record: JobRecord) -> None:
        async with self._lock:
            self._jobs[record.job_id] = record
        await self._persist(record)

    async def get(self, job_id: str) -> Optional[JobRecord]:
        async with self._lock:
            rec = self._jobs.get(job_id)
        if rec:
            return rec
        raw = await self._redis.get(self._redis_key(job_id))
        if raw:
            return self._from_json(raw)
        return None

    async def update(
        self,
        job_id:   str,
        *,
        status:   Optional[str]   = None,
        progress: Optional[float] = None,
        message:  Optional[str]   = None,
        error:    Optional[str]   = None,
        stems:    Optional[List[StemEntry]] = None,
    ) -> Optional[JobRecord]:
        async with self._lock:
            rec = self._jobs.get(job_id)
            if not rec:
                return None
            if status   is not None: rec.status   = status
            if progress is not None: rec.progress = progress
            if message  is not None: rec.message  = message
            if error    is not None: rec.error    = error
            if stems    is not None: rec.stems    = stems
            rec.updated_at = int(time.time() * 1000)

        await self._persist(rec)
        await self._notify_watchers(job_id, rec)
        return rec

    async def add_stem_chunk(
        self,
        job_id:        str,
        stem_id:       str,
        chunk_index:   int,
        start_time_sec: float,
        duration_sec:  float,
        storage_ref:   str,
    ) -> None:
        """Record a newly-ready stem chunk and notify all chunk watchers immediately."""
        async with self._lock:
            rec = self._jobs.get(job_id)
            if not rec:
                return
            if stem_id not in rec.stem_chunk_refs:
                rec.stem_chunk_refs[stem_id] = []
            rec.stem_chunk_refs[stem_id].append({
                "chunk_index":    chunk_index,
                "start_time_sec": start_time_sec,
                "duration_sec":   duration_sec,
                "storage_ref":    storage_ref,
            })
            rec.updated_at = int(time.time() * 1000)

        event = {
            "stem_id":        stem_id,
            "chunk_index":    chunk_index,
            "start_time_sec": start_time_sec,
            "duration_sec":   duration_sec,
        }
        await self._notify_chunk_watchers(job_id, event)
        # Also notify job watchers so WS clients see new stems
        rec = self._jobs.get(job_id)
        if rec:
            await self._notify_watchers(job_id, rec)

    async def list_jobs(self, limit: int = 100) -> List[JobRecord]:
        async with self._lock:
            return list(self._jobs.values())[-limit:]

    async def delete(self, job_id: str) -> None:
        async with self._lock:
            self._jobs.pop(job_id, None)
        await self._redis.delete(self._redis_key(job_id))

    # ── Watchers ──────────────────────────────────────────────────────────────

    def add_watcher(self, job_id: str) -> asyncio.Queue:
        q = asyncio.Queue()
        self._watchers.setdefault(job_id, []).append(q)
        return q

    def remove_watcher(self, job_id: str, q: asyncio.Queue) -> None:
        try:
            self._watchers.get(job_id, []).remove(q)
        except ValueError:
            pass

    def add_chunk_watcher(self, job_id: str) -> asyncio.Queue:
        q = asyncio.Queue()
        self._chunk_watchers.setdefault(job_id, []).append(q)
        return q

    def remove_chunk_watcher(self, job_id: str, q: asyncio.Queue) -> None:
        try:
            self._chunk_watchers.get(job_id, []).remove(q)
        except ValueError:
            pass

    async def _notify_watchers(self, job_id: str, rec: JobRecord) -> None:
        for q in self._watchers.get(job_id, []):
            try:
                q.put_nowait(rec)
            except asyncio.QueueFull:
                pass

    async def _notify_chunk_watchers(self, job_id: str, event: dict) -> None:
        for q in self._chunk_watchers.get(job_id, []):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    # ── Persistence ───────────────────────────────────────────────────────────

    async def _persist(self, rec: JobRecord) -> None:
        try:
            await self._redis.set(
                self._redis_key(rec.job_id),
                json.dumps(rec.to_dict()),
                ex=86400 * 7,
            )
        except Exception as e:
            logger.warning("[JobStore] Redis persist failed: %s", e)

    def _from_json(self, raw: bytes) -> JobRecord:
        d = json.loads(raw)
        stems = [StemEntry(**s) for s in d.get("stems", []) if "stem_id" in s]
        rec = JobRecord(
            job_id         = d["job_id"],
            file_path      = d["file_path"],
            demucs_model   = d["demucs_model"],
            vocal_split    = d["vocal_split"],
            drum_split     = d["drum_split"],
            expected_stems = d.get("expected_stems", []),
            status         = d["status"],
            progress       = d.get("progress", 0.0),
            message        = d.get("message", ""),
            stems          = stems,
            error          = d.get("error", ""),
            created_at     = d["created_at"],
            updated_at     = d["updated_at"],
        )
        if rec.status in (PENDING, RUNNING):
            rec.status = FAILED
            rec.error  = "Orchestrator restarted during job"
        return rec
