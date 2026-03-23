"""
rest_server.py
--------------
FastAPI REST + SSE server for the Exporter service.

Endpoints
---------
POST /api/v1/render
    Start a render job. Body: JSON matching RenderSpec fields.
    Returns: { render_id, status }

GET /api/v1/render/{render_id}/progress
    Server-Sent Events stream of RenderProgress updates.

GET /api/v1/render/{render_id}/status
    Current checkpoint status (non-streaming).

GET /api/v1/render/{render_id}/download
    FileResponse for the completed output file.

POST /api/v1/render/{render_id}/cancel
    Cancel an in-progress render.

GET /health
GET /metrics/prometheus
"""
import asyncio
import json
import logging
import os
import time
import uuid
from typing import AsyncIterator, Optional

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from typing import List, Dict, Any

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Pydantic request models (mirror RenderSpec)
# ─────────────────────────────────────────────────────────────────────────────

class EQBandModel(BaseModel):
    frequency_hz: float = 1000.0
    gain_db:      float = 0.0
    q:            float = 1.0
    type:         str   = "peak"


class StemConfigModel(BaseModel):
    stem_id:           str
    storage_ref:       str
    gain_db:           float = 0.0
    muted:             bool  = False
    pan:               float = 0.0
    pitch_semitones:   float = 0.0
    tempo_factor:      float = 1.0
    preserve_formants: bool  = False
    eq_bands:          List[EQBandModel] = Field(default_factory=list)
    reverb_mix:        float = 0.0
    delay_time_ms:     float = 0.0
    delay_feedback:    float = 0.0
    fade_in_ms:        float = 0.0
    fade_out_ms:       float = 0.0


class MasterConfigModel(BaseModel):
    output_gain_db:       float = 0.0
    normalize:            bool  = True
    limiter_ceiling_db:   float = -1.0
    compress:             bool  = True
    compressor_threshold: float = -18.0
    compressor_ratio:     float = 4.0
    dither:               bool  = False


class RenderRequestModel(BaseModel):
    job_id:              str
    render_id:           Optional[str] = None   # auto-generated if omitted
    stems:               List[StemConfigModel]
    master:              MasterConfigModel = Field(default_factory=MasterConfigModel)
    output_format:       str = "wav"
    output_sample_rate:  int = 44100
    output_bit_depth:    int = 24
    chunk_overlap_ms:    int = 50
    video_source_ref:    str = ""
    stream_progressive:  bool = True
    checkpoint_interval: int = 10


# ─────────────────────────────────────────────────────────────────────────────
# In-memory progress store (keyed by render_id → asyncio.Queue of SSE events)
# ─────────────────────────────────────────────────────────────────────────────

_sse_queues: Dict[str, asyncio.Queue] = {}


def create_app(redis_client, grpc_servicer) -> FastAPI:
    from .renderer  import (
        Renderer, RenderSpec, StemRenderSpec, MasterParams,
        ProgressUpdate, get_render_manager,
    )
    from .checkpoint import ExporterCheckpoint, acquire_render_lock, release_render_lock
    from .config     import get_config
    from concurrent.futures import ThreadPoolExecutor

    app  = FastAPI(title="Exporter Service", version="1.0.0")
    cfg  = get_config()
    ckpt = ExporterCheckpoint(redis_client)
    mgr  = get_render_manager()
    pool = ThreadPoolExecutor(max_workers=cfg.worker_threads)

    # ── Helper: run a render and push updates to SSE queue ──────────────────

    async def _run_render(spec: RenderSpec, q: asyncio.Queue):
        loop         = asyncio.get_event_loop()
        cancel_event = mgr.start(spec.render_id)

        async def _ckpt(chunk_idx, chunk_paths):
            await ckpt.save(spec.render_id, chunk_idx, chunk_paths, "running")

        renderer = Renderer(spec, q, cancel_event, checkpoint_fn=_ckpt)
        try:
            output_path = await loop.run_in_executor(
                pool, lambda: renderer.run(loop)
            )
            if output_path:
                await ckpt.mark_completed(spec.render_id, output_path)
            else:
                await ckpt.mark_failed(spec.render_id, "Render failed or cancelled")
        except Exception as e:
            logger.exception("[REST] render error: %s", e)
            await ckpt.mark_failed(spec.render_id, str(e))
        finally:
            await release_render_lock(redis_client, spec.render_id)
            mgr.done(spec.render_id)

    # ── POST /api/v1/render ──────────────────────────────────────────────────

    @app.post("/api/v1/render")
    async def start_render(body: RenderRequestModel, background: BackgroundTasks):
        render_id = body.render_id or str(uuid.uuid4())

        locked = await acquire_render_lock(redis_client, render_id)
        if not locked:
            existing = await ckpt.load(render_id)
            if existing:
                return {"render_id": render_id, "status": existing.get("status", "unknown")}
            raise HTTPException(409, f"Render {render_id} already in progress")

        stems = [
            StemRenderSpec(
                stem_id           = s.stem_id,
                storage_ref       = s.storage_ref,
                gain_db           = s.gain_db,
                muted             = s.muted,
                pan               = s.pan,
                pitch_semitones   = s.pitch_semitones,
                tempo_factor      = s.tempo_factor or 1.0,
                preserve_formants = s.preserve_formants,
                eq_bands          = [b.dict() for b in s.eq_bands],
                reverb_mix        = s.reverb_mix,
                delay_time_ms     = s.delay_time_ms,
                delay_feedback    = s.delay_feedback,
                fade_in_ms        = s.fade_in_ms,
                fade_out_ms       = s.fade_out_ms,
            )
            for s in body.stems
        ]

        master = MasterParams(
            output_gain_db       = body.master.output_gain_db,
            normalize            = body.master.normalize,
            limiter_ceiling_db   = body.master.limiter_ceiling_db,
            compress             = body.master.compress,
            compressor_threshold = body.master.compressor_threshold,
            compressor_ratio     = body.master.compressor_ratio,
            dither               = body.master.dither,
            bit_depth            = body.output_bit_depth,
        )

        spec = RenderSpec(
            render_id           = render_id,
            job_id              = body.job_id,
            stems               = stems,
            master              = master,
            output_format       = body.output_format,
            output_sample_rate  = body.output_sample_rate,
            output_bit_depth    = body.output_bit_depth,
            chunk_overlap_ms    = body.chunk_overlap_ms,
            video_source_ref    = body.video_source_ref,
            stream_progressive  = body.stream_progressive,
            checkpoint_interval = body.checkpoint_interval,
        )

        q = asyncio.Queue()
        _sse_queues[render_id] = q

        background.add_task(_run_render, spec, q)

        return {"render_id": render_id, "status": "started"}

    # ── GET /api/v1/render/{render_id}/progress (SSE) ────────────────────────

    @app.get("/api/v1/render/{render_id}/progress")
    async def render_progress_sse(render_id: str):
        q = _sse_queues.get(render_id)
        if q is None:
            # Check checkpoint for a completed render
            existing = await ckpt.load(render_id)
            if existing and existing.get("status") == "completed":
                async def _done():
                    data = json.dumps({
                        "render_id":   render_id,
                        "progress_pct": 100.0,
                        "stage":       "done",
                        "is_final":    True,
                        "output_ref":  f"local://{existing.get('output_path', '')}",
                    })
                    yield f"data: {data}\n\n"
                return StreamingResponse(_done(), media_type="text/event-stream")
            raise HTTPException(404, f"No active render for {render_id}")

        async def _stream() -> AsyncIterator[str]:
            while True:
                try:
                    update: ProgressUpdate = await asyncio.wait_for(q.get(), timeout=30.0)
                    data = json.dumps({
                        "render_id":    update.render_id,
                        "chunk_index":  update.chunk_index,
                        "total_chunks": update.total_chunks,
                        "progress_pct": update.progress_pct,
                        "stage":        update.stage,
                        "output_ref":   update.output_ref,
                        "is_final":     update.is_final,
                        "error":        update.error,
                    })
                    yield f"data: {data}\n\n"
                    if update.is_final:
                        _sse_queues.pop(render_id, None)
                        break
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"

        return StreamingResponse(_stream(), media_type="text/event-stream")

    # ── GET /api/v1/render/{render_id}/status ────────────────────────────────

    @app.get("/api/v1/render/{render_id}/status")
    async def render_status(render_id: str):
        data = await ckpt.load(render_id)
        if not data:
            raise HTTPException(404, f"Render {render_id} not found")
        return data

    # ── GET /api/v1/render/{render_id}/download ──────────────────────────────

    @app.get("/api/v1/render/{render_id}/download")
    async def render_download(render_id: str):
        data = await ckpt.load(render_id)
        if not data or data.get("status") != "completed":
            raise HTTPException(404, "Render not completed yet")
        output_path = data.get("output_path", "")
        if not os.path.exists(output_path):
            raise HTTPException(404, f"Output file missing: {output_path}")
        filename = os.path.basename(output_path)
        return FileResponse(output_path, filename=filename)

    # ── POST /api/v1/render/{render_id}/cancel ───────────────────────────────

    @app.post("/api/v1/render/{render_id}/cancel")
    async def cancel_render(render_id: str):
        cancelled = mgr.cancel(render_id)
        if not cancelled:
            return {"cancelled": False, "reason": "Not active"}
        await ckpt.mark_failed(render_id, "Cancelled by user")
        return {"cancelled": True}

    # ── Health + Metrics ──────────────────────────────────────────────────────

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "exporter", "ts": time.time()}

    @app.get("/metrics/prometheus")
    async def metrics():
        try:
            from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
            from fastapi.responses import Response
            return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
        except ImportError:
            return {"error": "prometheus_client not installed"}

    return app
