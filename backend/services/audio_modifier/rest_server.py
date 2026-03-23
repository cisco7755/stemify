import logging
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import Optional, List
from .session_manager import _sessions, get_session, apply_delta
from . import grpc_server as _gs

logger = logging.getLogger(__name__)
app = FastAPI(title="Audio Modifier Service", version="1.0.0")


class DeltaRequest(BaseModel):
    session_id: str
    stem_id: str
    field: str
    value: str


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "active_sessions": len(_sessions),
        "service": "audio-modifier",
        "cache_stats": _gs._cache.stats() if _gs._cache else {},
    }


@app.get("/api/v1/sessions/{session_id}")
async def get_session_info(session_id: str):
    session = get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return {
        "session_id": session_id,
        "job_id": session.job_id,
        "status": session.status.value,
        "config_hash": session.config.config_hash,
        "stems": list(session.config.stems.keys()),
        "pending_config": session.pending_config.config_hash if session.pending_config else None,
        "transition_chunk": session.transition_chunk,
    }


@app.post("/api/v1/delta")
async def post_delta(req: DeltaRequest):
    new_hash = apply_delta(req.session_id, req.stem_id, req.field, req.value, 0)
    if new_hash is None:
        raise HTTPException(status_code=400, detail="Failed to apply delta")
    return {"success": True, "new_config_hash": new_hash}


@app.get("/metrics/prometheus")
async def metrics():
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
    from fastapi.responses import Response
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
