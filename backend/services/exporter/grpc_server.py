"""
grpc_server.py
--------------
gRPC service implementation for the Exporter.

ExporterService RPCs:
  Render         — streaming render with progressive RenderProgress updates
  CancelRender   — cancel an in-progress render
"""
import asyncio
import logging
import sys
import os
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

# Proto stubs imported after generation in main.py
def _import_stubs():
    proto_dir = os.path.join(os.path.dirname(__file__), "proto")
    if proto_dir not in sys.path:
        sys.path.insert(0, proto_dir)
    import exporter_pb2
    import exporter_pb2_grpc
    return exporter_pb2, exporter_pb2_grpc


from .config    import get_config
from .renderer  import (
    Renderer, RenderSpec, StemRenderSpec, MasterParams,
    ProgressUpdate, get_render_manager,
)
from .checkpoint import ExporterCheckpoint, acquire_render_lock, release_render_lock


_executor = ThreadPoolExecutor(max_workers=get_config().worker_threads)


def _parse_render_request(req, pb2) -> RenderSpec:
    """Convert gRPC RenderRequest → RenderSpec dataclass."""
    stems = []
    for s in req.stems:
        eq_bands = [
            {
                "frequency_hz": b.frequency_hz,
                "gain_db":      b.gain_db,
                "q":            b.q,
                "type":         b.type,
            }
            for b in s.eq_bands
        ]
        stems.append(StemRenderSpec(
            stem_id           = s.stem_id,
            storage_ref       = s.storage_ref,
            gain_db           = s.gain_db,
            muted             = s.muted,
            pan               = s.pan,
            pitch_semitones   = s.pitch_semitones,
            tempo_factor      = s.tempo_factor if s.tempo_factor > 0 else 1.0,
            preserve_formants = s.preserve_formants,
            eq_bands          = eq_bands,
            reverb_mix        = s.reverb_mix,
            delay_time_ms     = s.delay_time_ms,
            delay_feedback    = s.delay_feedback,
            fade_in_ms        = s.fade_in_ms,
            fade_out_ms       = s.fade_out_ms,
        ))

    master = MasterParams(
        output_gain_db       = req.master.output_gain_db,
        normalize            = req.master.normalize,
        limiter_ceiling_db   = req.master.limiter_ceiling_db or -1.0,
        compress             = req.master.compress,
        compressor_threshold = req.master.compressor_threshold or -18.0,
        compressor_ratio     = req.master.compressor_ratio     or 4.0,
        dither               = req.master.dither,
        bit_depth            = req.output_bit_depth or 24,
    )

    return RenderSpec(
        render_id           = req.render_id,
        job_id              = req.job_id,
        stems               = stems,
        master              = master,
        output_format       = req.output_format or "wav",
        output_sample_rate  = req.output_sample_rate or 44100,
        output_bit_depth    = req.output_bit_depth or 24,
        chunk_overlap_ms    = req.chunk_overlap_ms or 50,
        video_source_ref    = req.video_source_ref or "",
        stream_progressive  = req.stream_progressive,
        checkpoint_interval = req.checkpoint_interval or 10,
    )


def _progress_to_proto(p: ProgressUpdate, pb2):
    return pb2.RenderProgress(
        render_id    = p.render_id,
        chunk_index  = p.chunk_index,
        total_chunks = p.total_chunks,
        progress_pct = p.progress_pct,
        stage        = p.stage,
        output_ref   = p.output_ref,
        is_final     = p.is_final,
        error        = p.error,
    )


class ExporterServicer:

    def __init__(self, redis_client):
        self._redis      = redis_client
        self._checkpoint = ExporterCheckpoint(redis_client)

    async def Render(self, request, context):
        pb2, _ = _import_stubs()
        cfg     = get_config()
        manager = get_render_manager()

        spec = _parse_render_request(request, pb2)
        logger.info("[gRPC] Render request render_id=%s job_id=%s stems=%d",
                    spec.render_id, spec.job_id, len(spec.stems))

        # Distributed lock — reject duplicate renders
        locked = await acquire_render_lock(self._redis, spec.render_id)
        if not locked:
            # Check if there's a completed checkpoint
            ckpt = await self._checkpoint.load(spec.render_id)
            if ckpt and ckpt.get("status") == "completed":
                output_ref = f"local://{ckpt.get('output_path', '')}"
                yield _progress_to_proto(ProgressUpdate(
                    render_id=spec.render_id, chunk_index=0, total_chunks=1,
                    progress_pct=100.0, stage="done",
                    output_ref=output_ref, is_final=True,
                ), pb2)
                return
            yield _progress_to_proto(ProgressUpdate(
                render_id=spec.render_id, chunk_index=0, total_chunks=0,
                progress_pct=0.0, stage="error", is_final=True,
                error="Render already in progress",
            ), pb2)
            return

        cancel_event = manager.start(spec.render_id)
        progress_q   = asyncio.Queue()
        loop         = asyncio.get_event_loop()

        async def _checkpoint_fn(chunk_idx: int, chunk_paths: list):
            await self._checkpoint.save(
                spec.render_id, chunk_idx, chunk_paths, status="running"
            )

        renderer = Renderer(spec, progress_q, cancel_event,
                            checkpoint_fn=_checkpoint_fn)

        # Run render in thread pool
        render_future = loop.run_in_executor(
            _executor,
            lambda: renderer.run(loop),
        )

        # Stream progress updates as they arrive
        try:
            while True:
                try:
                    update = await asyncio.wait_for(progress_q.get(), timeout=2.0)
                    yield _progress_to_proto(update, pb2)
                    if update.is_final:
                        break
                except asyncio.TimeoutError:
                    # Check if render future finished
                    if render_future.done():
                        # Drain remaining updates
                        while not progress_q.empty():
                            update = progress_q.get_nowait()
                            yield _progress_to_proto(update, pb2)
                        break
        finally:
            await release_render_lock(self._redis, spec.render_id)
            manager.done(spec.render_id)

            try:
                output_path = await render_future
                if output_path:
                    await self._checkpoint.mark_completed(spec.render_id, output_path)
                else:
                    err = cancel_event.is_set() and "Cancelled" or "Render failed"
                    await self._checkpoint.mark_failed(spec.render_id, err)
            except Exception as e:
                logger.exception("[gRPC] Render future error: %s", e)
                await self._checkpoint.mark_failed(spec.render_id, str(e))

    async def CancelRender(self, request, context):
        pb2, _ = _import_stubs()
        cancelled = get_render_manager().cancel(request.render_id)
        logger.info("[gRPC] CancelRender render_id=%s  cancelled=%s",
                    request.render_id, cancelled)
        return pb2.CancelAck(cancelled=cancelled)


async def create_grpc_server(redis_client) -> "grpc.aio.Server":
    import grpc.aio as grpc_aio
    _, pb2_grpc = _import_stubs()
    from .config import get_config

    cfg     = get_config()
    server  = grpc_aio.server()
    servicer = ExporterServicer(redis_client)
    pb2_grpc.add_ExporterServiceServicer_to_server(servicer, server)
    server.add_insecure_port(f"[::]:{cfg.grpc_port}")
    logger.info("[gRPC] Exporter server on port %d", cfg.grpc_port)
    return server
