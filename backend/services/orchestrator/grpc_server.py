"""
grpc_server.py
--------------
gRPC service implementation for the Orchestrator.

OrchestratorService RPCs:
  SubmitJob     — create and enqueue a job
  GetJobStatus  — point-in-time status
  CancelJob     — request cancellation
  PushConfig    — route StemConfigDelta to Modifier service
  TriggerRender — start a render job via Exporter
  WatchJob      — streaming status updates
"""
import asyncio
import logging
import os
import sys
import uuid

logger = logging.getLogger(__name__)


def _import_stubs():
    proto_dir = os.path.join(os.path.dirname(__file__), "proto")
    if proto_dir not in sys.path:
        sys.path.insert(0, proto_dir)
    import orchestrator_pb2
    import orchestrator_pb2_grpc
    return orchestrator_pb2, orchestrator_pb2_grpc


from .config    import get_config
from .job_store import JobRecord, JobStore, StemEntry, PENDING, RUNNING, COMPLETED, FAILED, CANCELLED
from .pipeline  import JobPipeline


def _record_to_proto(rec: JobRecord, pb2):
    stems = [
        pb2.StemInfo(
            stem_id     = s.stem_id,
            storage_ref = s.storage_ref,
            chunk_count = s.chunk_count,
            duration_ms = s.duration_ms,
        )
        for s in rec.stems
    ]
    return pb2.JobStatusResponse(
        job_id     = rec.job_id,
        status     = rec.status,
        progress   = rec.progress,
        message    = rec.message,
        stems      = stems,
        error      = rec.error,
        created_at = rec.created_at,
        updated_at = rec.updated_at,
    )


class OrchestratorServicer:

    def __init__(self, job_store: JobStore, pipeline: JobPipeline, redis_client):
        self._store    = job_store
        self._pipeline = pipeline
        self._redis    = redis_client
        self._cfg      = get_config()
        self._sem      = asyncio.Semaphore(get_config().max_concurrent_jobs)

    async def SubmitJob(self, request, context):
        pb2, _ = _import_stubs()
        job_id = request.job_id or str(uuid.uuid4())

        # Duplicate check
        existing = await self._store.get(job_id)
        if existing and existing.status not in (FAILED, CANCELLED):
            return pb2.SubmitJobResponse(
                job_id  = job_id,
                status  = "duplicate",
                message = f"Job already exists with status {existing.status}",
            )

        rec = JobRecord(
            job_id         = job_id,
            file_path      = request.file_path,
            demucs_model   = request.demucs_model or "htdemucs_6s",
            vocal_split    = request.vocal_split,
            drum_split     = request.drum_split,
            expected_stems = list(request.expected_stems),
        )
        await self._store.create(rec)

        # Dispatch pipeline as a background task, respecting concurrency semaphore
        asyncio.create_task(self._run_with_sem(job_id))

        logger.info("[gRPC] SubmitJob job_id=%s file=%s", job_id, request.file_path)
        return pb2.SubmitJobResponse(job_id=job_id, status="queued")

    async def _run_with_sem(self, job_id: str):
        async with self._sem:
            await self._pipeline.run(job_id)

    async def GetJobStatus(self, request, context):
        pb2, _ = _import_stubs()
        rec = await self._store.get(request.job_id)
        if not rec:
            from grpc import StatusCode
            await context.abort(StatusCode.NOT_FOUND, f"Job {request.job_id} not found")
        return _record_to_proto(rec, pb2)

    async def CancelJob(self, request, context):
        pb2, _ = _import_stubs()
        rec = await self._store.get(request.job_id)
        if not rec:
            return pb2.CancelJobResponse(cancelled=False, message="Job not found")
        if rec.status in (COMPLETED, FAILED, CANCELLED):
            return pb2.CancelJobResponse(cancelled=False,
                                         message=f"Job already {rec.status}")
        rec.cancel_event.set()
        await self._store.update(request.job_id, status=CANCELLED, message="Cancellation requested")
        return pb2.CancelJobResponse(cancelled=True)

    async def PushConfig(self, request, context):
        """Forward config delta to the Modifier service."""
        pb2, _ = _import_stubs()
        cfg = self._cfg

        try:
            import grpc.aio as grpc_aio
            proto_dir = os.path.join(os.path.dirname(__file__), '..', 'audio_modifier', 'proto')
            if proto_dir not in sys.path:
                sys.path.insert(0, os.path.abspath(proto_dir))
            import modifier_pb2 as mpb2
            import modifier_pb2_grpc as mpb2_grpc

            channel = grpc_aio.insecure_channel(cfg.modifier_addr)
            stub    = mpb2_grpc.ModifierServiceStub(channel)

            delta = mpb2.ConfigDelta(
                session_id = request.session_id,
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
                    for s in request.stems
                ],
            )
            resp = await stub.ApplyConfigDelta(delta, timeout=5)
            await channel.close()

            return pb2.PushConfigResponse(
                accepted    = True,
                config_hash = resp.config_hash,
            )
        except Exception as e:
            logger.warning("[gRPC] PushConfig error: %s", e)
            return pb2.PushConfigResponse(accepted=False, config_hash="")

    async def TriggerRender(self, request, context):
        """Forward render request to the Exporter service."""
        pb2, _ = _import_stubs()
        cfg    = self._cfg

        # Collect stem refs from the job
        rec = await self._store.get(request.job_id)
        if not rec:
            return pb2.TriggerRenderResponse(render_id="", status="job_not_found")
        if rec.status != COMPLETED:
            return pb2.TriggerRenderResponse(render_id="",
                                              status=f"job_not_ready:{rec.status}")

        render_id = request.render_id or str(uuid.uuid4())

        try:
            import grpc.aio as grpc_aio
            proto_dir = os.path.join(os.path.dirname(__file__), '..', 'exporter', 'proto')
            if proto_dir not in sys.path:
                sys.path.insert(0, os.path.abspath(proto_dir))
            import exporter_pb2 as epb2
            import exporter_pb2_grpc as epb2_grpc

            channel = grpc_aio.insecure_channel(cfg.exporter_addr)
            stub    = epb2_grpc.ExporterServiceStub(channel)

            stem_cfgs = [
                epb2.StemRenderConfig(
                    stem_id    = s.stem_id,
                    storage_ref = s.storage_ref,
                    gain_db    = 0.0,
                    muted      = False,
                )
                for s in rec.stems
            ]

            render_req = epb2.RenderRequest(
                job_id            = request.job_id,
                render_id         = render_id,
                stems             = stem_cfgs,
                output_format     = request.output_format or "wav",
                output_sample_rate = request.output_sr or 44100,
                output_bit_depth  = request.output_bit_depth or 24,
                video_source_ref  = request.video_source or "",
                stream_progressive = False,
            )

            # Fire and forget — client polls Exporter REST for progress
            asyncio.create_task(
                self._fire_render(stub, render_req, channel)
            )

            return pb2.TriggerRenderResponse(render_id=render_id, status="started")

        except Exception as e:
            logger.warning("[gRPC] TriggerRender error: %s", e)
            return pb2.TriggerRenderResponse(render_id="", status=f"error:{e}")

    async def _fire_render(self, stub, req, channel):
        try:
            async for _ in stub.Render(req, timeout=3600):
                pass
        except Exception as e:
            logger.warning("[Orchestrator] render stream error: %s", e)
        finally:
            await channel.close()

    async def WatchJob(self, request, context):
        """Streaming RPC — push JobStatusResponse on every state change."""
        pb2, _ = _import_stubs()
        job_id = request.job_id

        rec = await self._store.get(job_id)
        if not rec:
            from grpc import StatusCode
            await context.abort(StatusCode.NOT_FOUND, f"Job {job_id} not found")
            return

        # Send initial state
        yield _record_to_proto(rec, pb2)

        q = self._store.add_watcher(job_id)
        try:
            while True:
                try:
                    updated = await asyncio.wait_for(q.get(), timeout=30.0)
                    yield _record_to_proto(updated, pb2)
                    if updated.status in (COMPLETED, FAILED, CANCELLED):
                        break
                except asyncio.TimeoutError:
                    # Send heartbeat (re-send current state)
                    current = await self._store.get(job_id)
                    if current:
                        yield _record_to_proto(current, pb2)
        finally:
            self._store.remove_watcher(job_id, q)


async def create_grpc_server(job_store, pipeline, redis_client) -> "grpc.aio.Server":
    import grpc.aio as grpc_aio
    _, pb2_grpc = _import_stubs()
    cfg = get_config()

    server   = grpc_aio.server()
    servicer = OrchestratorServicer(job_store, pipeline, redis_client)
    pb2_grpc.add_OrchestratorServiceServicer_to_server(servicer, server)
    server.add_insecure_port(f"[::]:{cfg.grpc_port}")
    logger.info("[gRPC] Orchestrator on port %d", cfg.grpc_port)
    return server
