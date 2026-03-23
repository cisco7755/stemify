import asyncio
import json
import logging
import os
import time
from typing import Optional

from fastapi import FastAPI, WebSocket, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from typing import List

from .config import get_config
from .models import PlaybackSession, SessionState, StemBufferEntry
from .barrier import BarrierManager
from .websocket_handler import (
    handle_websocket, register_session, get_session,
    set_barrier_manager, _sessions
)
from .redis_subscriber import ChunkReadySubscriber
from .observability import active_sessions, chunks_requested

logger = logging.getLogger(__name__)

app = FastAPI(title="Player Service", version="1.0.0")
config = get_config()

_barrier_manager: Optional[BarrierManager] = None
_subscriber: Optional[ChunkReadySubscriber] = None


class CreateSessionRequest(BaseModel):
    session_id: str
    job_id: str
    expected_stems: List[str]


@app.on_event("startup")
async def startup():
    global _barrier_manager, _subscriber
    _barrier_manager = BarrierManager(config.sync_release_timeout_ms)
    set_barrier_manager(_barrier_manager)

    async def on_chunk_ready(event: dict):
        """Called when Separator publishes a chunk_ready event."""
        job_id = event.get("job_id")
        stem_id = event.get("stem_id")
        chunk_index = event.get("chunk_index")
        storage_ref = event.get("storage_ref", "")
        checksum = event.get("checksum", "")
        is_last = event.get("is_last", False)

        # Find session for this job
        session = next((s for s in _sessions.values() if s.job_id == job_id), None)
        if not session:
            return

        entry = StemBufferEntry(
            chunk_index=chunk_index,
            storage_ref=storage_ref,
            checksum=checksum,
            start_time_sec=event.get("start_time_sec", 0.0),
            duration_sec=event.get("duration_sec", 2.0),
            sample_rate=44100,
            channels=2,
            is_last=is_last,
        )

        _barrier_manager.register_chunk(
            session.session_id, chunk_index, stem_id,
            entry, set(session.expected_stems)
        )

    _subscriber = ChunkReadySubscriber(config.redis_url, on_chunk_ready)
    try:
        await _subscriber.connect()
        logger.info("[Player] Redis subscriber connected")
        asyncio.create_task(_subscriber.listen())
    except Exception as e:
        logger.warning(f"[Player] Redis subscriber unavailable: {e}")


@app.post("/api/v1/sessions")
async def create_session(req: CreateSessionRequest):
    session = PlaybackSession(
        session_id=req.session_id,
        job_id=req.job_id,
        expected_stems=req.expected_stems,
    )
    register_session(session)
    if _subscriber:
        await _subscriber.subscribe_to_job(req.job_id)
    return {"session_id": req.session_id, "status": "created"}


@app.get("/api/v1/sessions/{session_id}")
async def get_session_info(session_id: str):
    session = get_session(session_id)
    if not session:
        raise HTTPException(404, f"Session {session_id} not found")
    return {
        "session_id": session_id,
        "job_id": session.job_id,
        "state": session.state.value,
        "current_chunk": session.current_chunk,
        "expected_stems": session.expected_stems,
        "master_volume": session.master_volume,
    }


@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    session = get_session(session_id)
    job_id = session.job_id if session else "unknown"
    await handle_websocket(websocket, session_id, job_id)


@app.get("/api/v1/chunks/{job_id}/{stem_id}/{chunk_index}")
async def serve_chunk(
    job_id: str,
    stem_id: str,
    chunk_index: int,
    range: Optional[str] = Query(None, alias="Range"),
):
    """
    HTTP endpoint to serve a stem chunk file (for browser audio fetching).
    Supports Range header for partial content.
    """
    chunks_requested.inc()

    # Find the storage ref from barriers
    session = next((s for s in _sessions.values() if s.job_id == job_id), None)
    if not session:
        raise HTTPException(404, "Session not found for job")

    barrier = _barrier_manager.get_barrier(session.session_id, chunk_index) if _barrier_manager else None
    if not barrier or stem_id not in barrier.arrived_stems:
        raise HTTPException(404, f"Chunk {chunk_index} for stem {stem_id} not ready")

    entry = barrier.arrived_stems[stem_id]
    path = entry.storage_ref.replace("local://", "")

    if not os.path.exists(path):
        raise HTTPException(404, f"Chunk file not found: {path}")

    return FileResponse(path, media_type="audio/wav")


@app.get("/api/v1/manifest/{job_id}")
async def get_manifest(job_id: str):
    """Return chunk manifest for a job."""
    session = next((s for s in _sessions.values() if s.job_id == job_id), None)
    if not session:
        raise HTTPException(404, "No session for job")
    return {
        "job_id": job_id,
        "session_id": session.session_id,
        "expected_stems": session.expected_stems,
        "current_chunk": session.current_chunk,
        "state": session.state.value,
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "active_sessions": len(_sessions),
        "service": "player",
    }


@app.get("/metrics/prometheus")
async def metrics():
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
