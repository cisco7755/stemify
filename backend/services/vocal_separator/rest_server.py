import logging
from fastapi import FastAPI, HTTPException
from .models import JobStatus
from . import grpc_server as _gs

logger = logging.getLogger(__name__)
app = FastAPI(title="Vocal Separator Service", version="1.0.0")


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "active_jobs": len([j for j in _gs._jobs.values() if j.status == JobStatus.RUNNING]),
        "total_jobs": len(_gs._jobs),
        "service": "vocal-separator",
    }


@app.get("/api/v1/jobs/{job_id}")
async def get_job(job_id: str):
    state = _gs._jobs.get(job_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return {
        "job_id": job_id,
        "status": state.status.value,
        "last_processed_chunk": state.last_processed_chunk,
        "parts_produced": state.parts_produced,
        "error": state.error,
    }


@app.get("/metrics/prometheus")
async def metrics():
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
    from fastapi.responses import Response
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
