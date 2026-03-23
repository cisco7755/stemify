import os
import asyncio
import hashlib
import logging
import shutil
import tempfile
import time
from typing import Optional, List
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, HTTPException, BackgroundTasks, Form
from fastapi.responses import JSONResponse
import aiofiles

from .config import get_config
from .models import JobStatus, JobConfig
from .validator import validate_upload, ValidationResult
from .decoder import probe_audio

logger = logging.getLogger(__name__)

# Import shared state from grpc_server
from . import grpc_server as _gs

app = FastAPI(title="Audio Extractor Service", version="1.0.0")
config = get_config()

UPLOAD_DIR = os.path.join(config.wal_path, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)


@app.get("/health")
async def health():
    from . import grpc_server as gs
    return {
        "status": "healthy",
        "active_jobs": len([j for j in gs._jobs.values() if j.status == JobStatus.RUNNING]),
        "total_jobs": len(gs._jobs),
        "service": "audio-extractor",
    }


@app.post("/api/v1/upload/{job_id}")
async def upload_file(
    job_id: str,
    file: UploadFile = File(...),
    preferred_sample_rate: int = Form(44100),
    chunk_duration: float = Form(10.0),
    first_chunk_duration: float = Form(1.0),
    overlap_percent: float = Form(0.1),
):
    """Upload a media file and register it for extraction."""
    # Save uploaded file
    ext = Path(file.filename).suffix.lower() if file.filename else ".tmp"
    dest_path = os.path.join(UPLOAD_DIR, f"{job_id}{ext}")

    try:
        async with aiofiles.open(dest_path, 'wb') as f:
            while chunk := await file.read(1024 * 1024):  # 1MB chunks
                await f.write(chunk)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Upload failed: {e}")

    # Validate
    result, msg = validate_upload(dest_path, config.max_file_size_bytes)
    if result != ValidationResult.VALID:
        os.unlink(dest_path)
        raise HTTPException(
            status_code=400 if result != ValidationResult.TOO_LARGE else 413,
            detail=f"Validation failed: {msg}"
        )

    # Probe
    try:
        info = probe_audio(dest_path)
    except Exception as e:
        os.unlink(dest_path)
        raise HTTPException(status_code=422, detail=f"Cannot probe audio: {e}")

    # Register in job configs
    cfg = JobConfig(
        job_id=job_id,
        input_path=dest_path,
        preferred_sample_rate=preferred_sample_rate,
        first_chunk_duration=first_chunk_duration,
        chunk_duration=chunk_duration,
        overlap_percent=overlap_percent,
    )
    _gs._job_configs[job_id] = cfg

    return {
        "job_id": job_id,
        "file": file.filename,
        "duration_sec": info.get("duration", 0),
        "sample_rate": info.get("sample_rate", preferred_sample_rate),
        "channels": info.get("channels", 2),
        "codec": info.get("codec", "unknown"),
        "format": info.get("format", "unknown"),
        "status": "ready",
    }


@app.get("/api/v1/jobs/{job_id}")
async def get_job_status(job_id: str):
    """Get job status and progress."""
    state = _gs._jobs.get(job_id)
    if not state:
        # Check if file uploaded but not started
        cfg = _gs._job_configs.get(job_id)
        if cfg:
            return {
                "job_id": job_id,
                "status": "uploaded",
                "message": "File uploaded, awaiting gRPC StartJob",
            }
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    return {
        "job_id": job_id,
        "status": state.status.value,
        "last_emitted_chunk": state.last_emitted_chunk,
        "last_acked_chunk": state.last_acked_chunk,
        "total_chunks": state.total_chunks,
        "duration_sec": state.duration_sec,
        "wal_chunks": len(state.wal_chunks),
        "error": state.error,
    }


@app.delete("/api/v1/jobs/{job_id}")
async def cancel_job(job_id: str):
    """Cancel a running job and clean up."""
    state = _gs._jobs.get(job_id)
    if state:
        state.status = JobStatus.CANCELLED

    cfg = _gs._job_configs.get(job_id)
    if cfg and cfg.input_path and os.path.exists(cfg.input_path):
        os.unlink(cfg.input_path)

    return {"job_id": job_id, "cancelled": True}


@app.get("/api/v1/jobs")
async def list_jobs():
    """List all jobs."""
    return [
        {
            "job_id": job_id,
            "status": state.status.value,
            "total_chunks": state.total_chunks,
            "last_acked_chunk": state.last_acked_chunk,
        }
        for job_id, state in _gs._jobs.items()
    ]


@app.get("/metrics/prometheus")
async def prometheus_metrics():
    """Expose Prometheus metrics."""
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
    from fastapi.responses import Response
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
