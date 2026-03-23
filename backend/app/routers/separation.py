"""
separation.py
-------------
FastAPI router — the single API the frontend talks to.

All requests go through the Orchestrator (port 8088).
If the Orchestrator is not reachable a 503 is returned immediately
so the user knows to start the services via ./start.sh.

Orchestrator field mapping
  job_id   → id
  PENDING/RUNNING/COMPLETED/FAILED/CANCELLED → queued/processing/completed/failed
  stems[].stem_id   → StemInfo.filename  (also used in /stems/{path} URL)
  created_at (unix ms) → ISO string
"""
import os
import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiofiles
import httpx
from fastapi import APIRouter, File, Form, UploadFile, HTTPException
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

logger  = logging.getLogger(__name__)
router  = APIRouter(prefix="/api", tags=["separation"])
ALLOWED = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".wma"}

ORCH_BASE    = os.getenv("ORCH_REST_URL",     "http://localhost:8088")
EXPORTER_URL = os.getenv("EXPORTER_REST_URL", "http://localhost:8087")

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/tmp/stemsplit_uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Lightweight in-memory store for upload filename metadata
# (Orchestrator doesn't persist the original filename)
_orch_meta: dict = {}


# ── Orchestrator helpers ──────────────────────────────────────────────────────

def _svc_unavailable(svc: str) -> HTTPException:
    return HTTPException(
        503,
        detail=f"{svc} service is not running. Start all services with ./start.sh",
    )


async def _orch_get(path: str) -> Optional[dict]:
    async with httpx.AsyncClient(timeout=3.0) as c:
        r = await c.get(f"{ORCH_BASE}{path}")
        r.raise_for_status()
        return r.json()


async def _orch_post(path: str, body: dict) -> dict:
    async with httpx.AsyncClient(timeout=10.0) as c:
        r = await c.post(f"{ORCH_BASE}{path}", json=body)
        r.raise_for_status()
        return r.json()


async def _orch_delete(path: str) -> dict:
    async with httpx.AsyncClient(timeout=3.0) as c:
        r = await c.delete(f"{ORCH_BASE}{path}")
        r.raise_for_status()
        return r.json()


# ── Mapping helpers ───────────────────────────────────────────────────────────

def _map_status(s: str) -> str:
    if s == "COMPLETED":               return "completed"
    if s in ("FAILED", "CANCELLED"):   return "failed"
    if s == "RUNNING":                 return "processing"
    return "queued"


def _stem_group(stem_id: str) -> str:
    # Drum sub-parts
    if stem_id.startswith("drum_") or stem_id in ("kick", "snare", "hihat", "cymbal", "toms"):
        return "drums"
    # Main drums stem → belongs to drums section
    if stem_id == "drums":
        return "drums"
    # Vocal sub-parts
    if (stem_id.startswith("vocal_") or stem_id in
            ("soprano", "alto", "tenor", "bass_voice",
             "lead_vocal", "backing_vocal", "harmony", "vocal_whisper")):
        return "vocals"
    # Main vocals stem → belongs to vocals section
    if stem_id == "vocals":
        return "vocals"
    # Instrument stems → instruments section
    if stem_id in ("guitar", "piano", "other"):
        return "instruments"
    # Bass is standalone
    return "main"


def _stem_name(stem_id: str) -> str:
    name = stem_id.replace("drum_", "").replace("_", " ")
    return name.title()


def _map_orch_job(d: dict) -> dict:
    job_id    = d.get("job_id") or d.get("id", "")
    meta      = _orch_meta.get(job_id, {})
    file_path = d.get("file_path", "")

    filename     = meta.get("filename") or (Path(file_path).name if file_path else "unknown")
    method       = meta.get("method", "optimized")
    demucs_model = meta.get("demucs_model") or d.get("demucs_model")

    stems = [
        {
            "name":       _stem_name(s.get("stem_id", "")),
            "filename":   s.get("stem_id", ""),
            "size_bytes": 0,
            "group":      _stem_group(s.get("stem_id", "")),
        }
        for s in d.get("stems", [])
    ]

    def _ts(v):
        if isinstance(v, (int, float)) and v > 0:
            return datetime.fromtimestamp(v / 1000, tz=timezone.utc).isoformat()
        return v or datetime.now(timezone.utc).isoformat()

    return {
        "id":           job_id,
        "filename":     filename,
        "method":       method,
        "demucs_model": demucs_model,
        "status":       _map_status(d.get("status", "PENDING")),
        "progress":     int(d.get("progress", 0)),
        "message":      d.get("message", ""),
        "stems":        stems,
        "created_at":   _ts(d.get("created_at")),
        "updated_at":   _ts(d.get("updated_at")),
        "error":        d.get("error") or None,
    }


# ── POST /api/jobs ────────────────────────────────────────────────────────────

@router.post("/jobs")
async def create_job(
    file: UploadFile = File(...),
    method: str = Form("optimized"),
    demucs_model: Optional[str] = Form(None),
):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(400, f"Unsupported file type '{suffix}'. Allowed: {', '.join(ALLOWED)}")

    input_path = str(UPLOAD_DIR / file.filename)
    async with aiofiles.open(input_path, "wb") as f:
        await f.write(await file.read())

    model  = demucs_model if method == "demucs" else "htdemucs_6s"
    job_id = str(uuid.uuid4())

    try:
        orch_resp = await _orch_post("/api/v1/jobs", {
            "job_id":       job_id,
            "file_path":    input_path,
            "demucs_model": model,
            "vocal_split":  True,
            "drum_split":   True,
        })
    except Exception:
        raise _svc_unavailable("Orchestrator")

    actual_id = orch_resp.get("job_id", job_id)
    _orch_meta[actual_id] = {"filename": file.filename, "method": method, "demucs_model": model}

    try:
        job_data = await _orch_get(f"/api/v1/jobs/{actual_id}")
        return _map_orch_job(job_data)
    except Exception:
        now = datetime.now(timezone.utc).isoformat()
        return {
            "id": actual_id, "filename": file.filename, "method": method,
            "demucs_model": model, "status": "queued", "progress": 0,
            "message": "Queued for processing", "stems": [],
            "created_at": now, "updated_at": now, "error": None,
        }


# ── GET /api/jobs ─────────────────────────────────────────────────────────────

@router.get("/jobs")
async def list_jobs():
    try:
        jobs = await _orch_get("/api/v1/jobs")
        return [_map_orch_job(j) for j in jobs]
    except Exception:
        raise _svc_unavailable("Orchestrator")


# ── GET /api/jobs/{job_id} ────────────────────────────────────────────────────

@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    try:
        job = await _orch_get(f"/api/v1/jobs/{job_id}")
        return _map_orch_job(job)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(404, "Job not found")
        raise _svc_unavailable("Orchestrator")
    except Exception:
        raise _svc_unavailable("Orchestrator")


# ── DELETE /api/jobs/{job_id} ─────────────────────────────────────────────────

@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str):
    try:
        result = await _orch_delete(f"/api/v1/jobs/{job_id}")
        _orch_meta.pop(job_id, None)
        return result
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(404, "Job not found")
        raise _svc_unavailable("Orchestrator")
    except Exception:
        raise _svc_unavailable("Orchestrator")


# ── GET /api/jobs/{job_id}/stream  (SSE progress) ────────────────────────────

@router.get("/jobs/{job_id}/stream")
async def stream_progress(job_id: str):

    try:
        orch_job = await _orch_get(f"/api/v1/jobs/{job_id}")
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(404, "Job not found")
        raise _svc_unavailable("Orchestrator")
    except Exception:
        raise _svc_unavailable("Orchestrator")

    async def _gen():
        mapped = _map_orch_job(orch_job)
        yield {"data": json.dumps(mapped), "event": "progress"}
        if mapped["status"] in ("completed", "failed"):
            return

        while True:
            await asyncio.sleep(0.8)
            try:
                data   = await _orch_get(f"/api/v1/jobs/{job_id}")
                mapped = _map_orch_job(data)
                yield {"data": json.dumps(mapped), "event": "progress"}
                if mapped["status"] in ("completed", "failed"):
                    break
            except Exception:
                yield {"data": json.dumps({"ping": True}), "event": "ping"}

    return EventSourceResponse(_gen())


# ── GET /api/jobs/{job_id}/stems/{stem_id}/chunk/{chunk_index} ────────────────
# NOTE: must come BEFORE the catch-all /stems/{stem_path:path} route

@router.get("/jobs/{job_id}/stems/{stem_id}/chunk/{chunk_index}")
async def download_stem_chunk(job_id: str, stem_id: str, chunk_index: int):
    """Proxy a single stem chunk from the Orchestrator."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as c:
            r = await c.get(
                f"{ORCH_BASE}/api/v1/jobs/{job_id}/stems/{stem_id}/chunk/{chunk_index}"
            )
            if r.status_code == 404:
                raise HTTPException(404, "Chunk not ready yet")
            r.raise_for_status()
            from fastapi.responses import Response
            return Response(
                content    = r.content,
                media_type = r.headers.get("content-type", "audio/ogg"),
            )
    except HTTPException:
        raise
    except Exception:
        raise _svc_unavailable("Orchestrator")


# ── GET /api/jobs/{job_id}/stems/{stem_path} ──────────────────────────────────

@router.get("/jobs/{job_id}/stems/{stem_path:path}")
async def download_stem(job_id: str, stem_path: str):
    _MIME = {".wav": "audio/wav", ".ogg": "audio/ogg", ".mp3": "audio/mpeg", ".flac": "audio/flac"}

    def _file_response(path: str, name: str):
        ext  = os.path.splitext(path)[1].lower()
        mime = _MIME.get(ext, "application/octet-stream")
        return FileResponse(path, media_type=mime, filename=name + ext)

    try:
        orch_job  = await _orch_get(f"/api/v1/jobs/{job_id}")
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise HTTPException(404, "Job not found")
        raise _svc_unavailable("Orchestrator")
    except Exception:
        raise _svc_unavailable("Orchestrator")

    raw_stems = orch_job.get("stems", [])
    stem = next((s for s in raw_stems if s.get("stem_id") == stem_path), None)
    if not stem:
        raise HTTPException(404, f"Stem '{stem_path}' not found in this job")

    ref  = stem.get("storage_ref", "")
    path = ref.replace("local://", "") if ref.startswith("local://") else ref
    if not path or not os.path.exists(path):
        raise HTTPException(404, f"Stem file not available yet")

    return _file_response(path, stem_path)


# ── GET /api/jobs/{job_id}/chunks-stream (SSE chunk events) ──────────────────

@router.get("/jobs/{job_id}/chunks-stream")
async def proxy_chunks_stream(job_id: str):
    """SSE proxy: forwards chunk_ready events from the Orchestrator."""

    async def _gen():
        try:
            async with httpx.AsyncClient(timeout=None) as c:
                async with c.stream(
                    "GET",
                    f"{ORCH_BASE}/api/v1/jobs/{job_id}/chunks-stream",
                    timeout=None,
                ) as resp:
                    async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            yield {"event": "chunk_ready", "data": line[5:].strip()}
                        elif "ping" in line:
                            yield {"event": "ping", "data": "{}"}
        except Exception as e:
            logger.warning("[API] chunks-stream proxy error: %s", e)
            yield {"event": "error", "data": json.dumps({"error": "Orchestrator disconnected"})}

    return EventSourceResponse(_gen())


# ── POST /api/jobs/{job_id}/render ────────────────────────────────────────────

@router.post("/jobs/{job_id}/render")
async def render_job(
    job_id: str,
    output_format: str = "wav",
    output_bit_depth: int = 24,
    output_sample_rate: int = 44100,
):
    """Proxy a render request to the Exporter service."""
    try:
        orch_job = await _orch_get(f"/api/v1/jobs/{job_id}")
    except Exception:
        raise _svc_unavailable("Orchestrator")

    if _map_status(orch_job.get("status", "")) != "completed":
        raise HTTPException(409, f"Job not completed (status={orch_job.get('status')})")

    raw_stems = [
        {"stem_id": s["stem_id"], "storage_ref": s["storage_ref"]}
        for s in orch_job.get("stems", [])
    ]

    render_id = str(uuid.uuid4())
    payload   = {
        "job_id": job_id, "render_id": render_id,
        "stems": [
            {"stem_id": s["stem_id"], "storage_ref": s["storage_ref"],
             "gain_db": 0.0, "muted": False}
            for s in raw_stems
        ],
        "output_format":      output_format,
        "output_bit_depth":   output_bit_depth,
        "output_sample_rate": output_sample_rate,
        "stream_progressive": False,
        "checkpoint_interval": 10,
        "master": {
            "normalize": True, "limiter_ceiling_db": -1.0, "compress": True,
            "dither": output_bit_depth <= 16,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as c:
            r = await c.post(f"{EXPORTER_URL}/api/v1/render", json=payload)
            r.raise_for_status()
            return r.json()
    except Exception:
        raise _svc_unavailable("Exporter")


# ── GET /api/models ───────────────────────────────────────────────────────────

@router.get("/models")
async def list_models():
    return {"models": [
        {"id": "htdemucs_6s",  "name": "HT Demucs 6-Stem ★",   "description": "6 instruments + voice types", "stems": ["vocals","drums","bass","guitar","piano","other"],  "quality": "High",      "speed": "Medium", "default": True},
        {"id": "htdemucs",     "name": "HT Demucs 4-Stem",      "description": "4 instruments",               "stems": ["vocals","drums","bass","other"],                   "quality": "High",      "speed": "Fast"},
        {"id": "htdemucs_ft",  "name": "HT Demucs Fine-tuned",  "description": "Best quality 4-stem",         "stems": ["vocals","drums","bass","other"],                   "quality": "Very High", "speed": "Slow"},
        {"id": "hdemucs_mmi",  "name": "H Demucs MMI",          "description": "Fastest model",               "stems": ["vocals","drums","bass","other"],                   "quality": "Good",      "speed": "Fast"},
        {"id": "mdx_extra",    "name": "MDX Extra",              "description": "Extra quality 4-stem",        "stems": ["vocals","drums","bass","other"],                   "quality": "Very High", "speed": "Medium"},
        {"id": "mdx_extra_q",  "name": "MDX Extra Q",            "description": "Quantized MDX, balanced",     "stems": ["vocals","drums","bass","other"],                   "quality": "High",      "speed": "Medium"},
    ]}
