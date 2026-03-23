"""
rest_server.py
--------------
FastAPI REST + WebSocket API for the Orchestrator.

Endpoints
---------
POST   /api/v1/jobs                      — Submit a separation job
GET    /api/v1/jobs                      — List recent jobs
GET    /api/v1/jobs/{job_id}             — Job status
DELETE /api/v1/jobs/{job_id}             — Cancel a job
WS     /ws/jobs/{job_id}                 — Real-time status updates (WebSocket)

POST   /api/v1/jobs/{job_id}/config      — Push a stem config delta to Modifier
POST   /api/v1/jobs/{job_id}/render      — Trigger a render via Exporter

GET    /health
GET    /metrics/prometheus
"""
import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ── Pydantic models ───────────────────────────────────────────────────────────

class SubmitJobRequest(BaseModel):
    file_path:      str
    demucs_model:   str  = "htdemucs_6s"
    vocal_split:    bool = False
    drum_split:     bool = True
    expected_stems: List[str] = Field(default_factory=list)
    job_id:         Optional[str] = None


class EQBandModel(BaseModel):
    frequency_hz: float = 1000.0
    gain_db:      float = 0.0
    q:            float = 1.0
    type:         str   = "peak"


class StemDeltaModel(BaseModel):
    stem_id:          str
    gain_db:          float = 0.0
    muted:            bool  = False
    pan:              float = 0.0
    pitch_semitones:  float = 0.0
    tempo_factor:     float = 1.0
    eq_bands:         List[EQBandModel] = Field(default_factory=list)
    reverb_mix:       float = 0.0
    delay_time_ms:    float = 0.0
    delay_feedback:   float = 0.0
    transition_chunk: int   = 0


class PushConfigRequest(BaseModel):
    session_id: str
    stems:      List[StemDeltaModel]


class TriggerRenderRequest(BaseModel):
    render_id:        Optional[str] = None
    output_format:    str  = "wav"
    output_sr:        int  = 44100
    output_bit_depth: int  = 24
    video_source:     str  = ""


# ─────────────────────────────────────────────────────────────────────────────

def create_app(job_store, pipeline, redis_client) -> FastAPI:
    from .job_store import JobRecord, COMPLETED, FAILED, CANCELLED, PENDING, RUNNING
    from .config    import get_config

    cfg = get_config()
    app = FastAPI(title="Orchestrator", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── POST /api/v1/jobs ─────────────────────────────────────────────────────

    @app.post("/api/v1/jobs", status_code=202)
    async def submit_job(body: SubmitJobRequest):
        job_id = body.job_id or str(uuid.uuid4())

        existing = await job_store.get(job_id)
        if existing and existing.status not in (FAILED, CANCELLED):
            return {"job_id": job_id, "status": existing.status, "duplicate": True}

        rec = JobRecord(
            job_id         = job_id,
            file_path      = body.file_path,
            demucs_model   = body.demucs_model,
            vocal_split    = body.vocal_split,
            drum_split     = body.drum_split,
            expected_stems = body.expected_stems,
        )
        await job_store.create(rec)
        asyncio.create_task(_run_with_sem(job_id))

        return {"job_id": job_id, "status": "queued"}

    _sem = asyncio.Semaphore(cfg.max_concurrent_jobs)

    async def _run_with_sem(job_id: str):
        async with _sem:
            await pipeline.run(job_id)

    # ── GET /api/v1/jobs ──────────────────────────────────────────────────────

    @app.get("/api/v1/jobs")
    async def list_jobs(limit: int = 50):
        jobs = await job_store.list_jobs(limit=limit)
        return [j.to_dict() for j in jobs]

    # ── GET /api/v1/jobs/{job_id} ─────────────────────────────────────────────

    @app.get("/api/v1/jobs/{job_id}")
    async def get_job(job_id: str):
        rec = await job_store.get(job_id)
        if not rec:
            raise HTTPException(404, f"Job {job_id} not found")
        return rec.to_dict()

    # ── DELETE /api/v1/jobs/{job_id} ─────────────────────────────────────────

    @app.delete("/api/v1/jobs/{job_id}")
    async def cancel_job(job_id: str):
        rec = await job_store.get(job_id)
        if not rec:
            raise HTTPException(404, f"Job {job_id} not found")
        if rec.status in (COMPLETED, FAILED, CANCELLED):
            return {"cancelled": False, "reason": f"Job already {rec.status}"}
        rec.cancel_event.set()
        await job_store.update(job_id, status=CANCELLED, message="Cancelled by user")
        return {"cancelled": True}

    # ── GET /api/v1/jobs/{job_id}/stems/{stem_id}/chunk/{chunk_index} ─────────

    @app.get("/api/v1/jobs/{job_id}/stems/{stem_id}/chunk/{chunk_index}")
    async def serve_stem_chunk(job_id: str, stem_id: str, chunk_index: int):
        """Serve a specific decoded stem chunk OGG/WAV file."""
        import os
        from fastapi.responses import FileResponse as _FR
        rec = await job_store.get(job_id)
        if not rec:
            raise HTTPException(404, "Job not found")
        chunks = rec.stem_chunk_refs.get(stem_id, [])
        chunk  = next((c for c in chunks if c["chunk_index"] == chunk_index), None)
        if not chunk:
            raise HTTPException(404, f"Chunk {chunk_index} not ready for stem {stem_id}")
        path = chunk["storage_ref"].replace("local://", "")
        if not os.path.exists(path):
            raise HTTPException(404, "Chunk file missing on disk")
        ext  = os.path.splitext(path)[1].lower()
        mime = {"ogg": "audio/ogg", "wav": "audio/wav"}.get(ext.lstrip('.'), "audio/ogg")
        return _FR(path, media_type=mime)

    # ── GET /api/v1/jobs/{job_id}/chunks-stream (SSE) ─────────────────────────

    @app.get("/api/v1/jobs/{job_id}/chunks-stream")
    async def stream_chunks_sse(job_id: str):
        """SSE stream: emits chunk_ready events as each stem segment is processed."""
        from sse_starlette.sse import EventSourceResponse as _SSE
        from .job_store import COMPLETED, FAILED, CANCELLED
        import json as _json

        rec = await job_store.get(job_id)
        if not rec:
            raise HTTPException(404, "Job not found")

        async def _gen():
            # 1. Replay already-available chunks
            for stem_id, chunks in list(rec.stem_chunk_refs.items()):
                for c in chunks:
                    yield {
                        "event": "chunk_ready",
                        "data":  _json.dumps({
                            "stem_id":        stem_id,
                            "chunk_index":    c["chunk_index"],
                            "start_time_sec": c["start_time_sec"],
                            "duration_sec":   c["duration_sec"],
                        }),
                    }

            if rec.status in (COMPLETED, FAILED, CANCELLED):
                return

            # 2. Subscribe to new chunks
            q = job_store.add_chunk_watcher(job_id)
            try:
                while True:
                    try:
                        evt = await asyncio.wait_for(q.get(), timeout=30.0)
                        yield {
                            "event": "chunk_ready",
                            "data":  _json.dumps(evt),
                        }
                    except asyncio.TimeoutError:
                        current = await job_store.get(job_id)
                        if current and current.status in (COMPLETED, FAILED, CANCELLED):
                            break
                        yield {"event": "ping", "data": "{}"}
            finally:
                job_store.remove_chunk_watcher(job_id, q)

        return _SSE(_gen())

    # ── POST /api/v1/jobs/{job_id}/config ─────────────────────────────────────

    @app.post("/api/v1/jobs/{job_id}/config")
    async def push_config(job_id: str, body: PushConfigRequest):
        """Route a stem config delta to the Modifier service."""
        rec = await job_store.get(job_id)
        if not rec:
            raise HTTPException(404, f"Job {job_id} not found")

        try:
            import grpc.aio as grpc_aio, sys, os as _os
            proto_dir = _os.path.join(_os.path.dirname(__file__), '..', 'audio_modifier', 'proto')
            if proto_dir not in sys.path:
                sys.path.insert(0, _os.path.abspath(proto_dir))
            import modifier_pb2 as mpb2
            import modifier_pb2_grpc as mpb2_grpc

            channel = grpc_aio.insecure_channel(cfg.modifier_addr)
            stub    = mpb2_grpc.ModifierServiceStub(channel)

            delta = mpb2.ConfigDelta(
                session_id = body.session_id,
                stems      = [
                    mpb2.StemConfigDelta(
                        stem_id          = s.stem_id,
                        gain_db          = s.gain_db,
                        muted            = s.muted,
                        pan              = s.pan,
                        pitch_semitones  = s.pitch_semitones,
                        tempo_factor     = s.tempo_factor,
                        eq_bands         = [
                            mpb2.EQBand(frequency_hz=b.frequency_hz, gain_db=b.gain_db,
                                        q=b.q, type=b.type)
                            for b in s.eq_bands
                        ],
                        reverb_mix       = s.reverb_mix,
                        delay_time_ms    = s.delay_time_ms,
                        delay_feedback   = s.delay_feedback,
                        transition_chunk = s.transition_chunk,
                    )
                    for s in body.stems
                ],
            )
            resp = await stub.ApplyConfigDelta(delta, timeout=5)
            await channel.close()
            return {"accepted": True, "config_hash": resp.config_hash}

        except Exception as e:
            logger.warning("[REST] push_config error: %s", e)
            return {"accepted": False, "error": str(e)}

    # ── POST /api/v1/jobs/{job_id}/render ─────────────────────────────────────

    @app.post("/api/v1/jobs/{job_id}/render")
    async def trigger_render(job_id: str, body: TriggerRenderRequest):
        """Start a render job via the Exporter service."""
        rec = await job_store.get(job_id)
        if not rec:
            raise HTTPException(404, f"Job {job_id} not found")
        if rec.status != COMPLETED:
            raise HTTPException(409, f"Job not completed (status={rec.status})")

        render_id = body.render_id or str(uuid.uuid4())

        try:
            import grpc.aio as grpc_aio, sys, os as _os
            proto_dir = _os.path.join(_os.path.dirname(__file__), '..', 'exporter', 'proto')
            if proto_dir not in sys.path:
                sys.path.insert(0, _os.path.abspath(proto_dir))
            import exporter_pb2 as epb2
            import exporter_pb2_grpc as epb2_grpc

            channel = grpc_aio.insecure_channel(cfg.exporter_addr)
            stub    = epb2_grpc.ExporterServiceStub(channel)

            stem_cfgs = [
                epb2.StemRenderConfig(stem_id=s.stem_id, storage_ref=s.storage_ref)
                for s in rec.stems
            ]
            render_req = epb2.RenderRequest(
                job_id            = job_id,
                render_id         = render_id,
                stems             = stem_cfgs,
                output_format     = body.output_format,
                output_sample_rate = body.output_sr,
                output_bit_depth  = body.output_bit_depth,
                video_source_ref  = body.video_source,
                stream_progressive = False,
            )

            async def _fire():
                try:
                    async for _ in stub.Render(render_req, timeout=3600):
                        pass
                except Exception as e:
                    logger.warning("[REST] render stream error: %s", e)
                finally:
                    await channel.close()

            asyncio.create_task(_fire())
            return {"render_id": render_id, "status": "started"}

        except Exception as e:
            raise HTTPException(500, f"Failed to start render: {e}")

    # ── WebSocket /ws/jobs/{job_id} ───────────────────────────────────────────

    @app.websocket("/ws/jobs/{job_id}")
    async def ws_job_status(websocket: WebSocket, job_id: str):
        await websocket.accept()

        rec = await job_store.get(job_id)
        if not rec:
            await websocket.send_json({"error": f"Job {job_id} not found"})
            await websocket.close()
            return

        # Send current state
        await websocket.send_json(rec.to_dict())

        if rec.status in (COMPLETED, FAILED, CANCELLED):
            await websocket.close()
            return

        q = job_store.add_watcher(job_id)
        try:
            while True:
                try:
                    updated: JobRecord = await asyncio.wait_for(q.get(), timeout=30.0)
                    await websocket.send_json(updated.to_dict())
                    if updated.status in (COMPLETED, FAILED, CANCELLED):
                        break
                except asyncio.TimeoutError:
                    try:
                        await websocket.send_json({"ping": True})
                    except Exception:
                        break
        except WebSocketDisconnect:
            pass
        finally:
            job_store.remove_watcher(job_id, q)
            try:
                await websocket.close()
            except Exception:
                pass

    # ── Health + Metrics ──────────────────────────────────────────────────────

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "orchestrator", "ts": time.time()}

    @app.get("/metrics/prometheus")
    async def metrics():
        try:
            from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
            from fastapi.responses import Response
            return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
        except ImportError:
            return {"error": "prometheus_client not installed"}

    return app
