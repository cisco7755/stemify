"""
pipeline.py
-----------
Orchestrator pipeline: dispatches a job through the microservice chain.

Stage order:
  1. Validate file
  2. Separate  — Separator.SeparateStream gRPC (30-second chunks streamed)
  3. VocalSep  — VocalSeparator.SeparateVocals gRPC (if vocal_split)
  4. Mark COMPLETED

Each StemChunk received from the Separator is immediately registered in the
JobStore via add_stem_chunk() so the frontend can start streaming playback
before the job is fully complete.

No fallbacks — if a required service is down the job fails with a clear error
so the user knows to start all services via ./start.sh.
"""
import asyncio
import logging
import os
import sys

logger = logging.getLogger(__name__)


_GRPC_OPTIONS = [
    ('grpc.max_send_message_length',         200 * 1024 * 1024),  # 200 MB
    ('grpc.max_receive_message_length',      200 * 1024 * 1024),  # 200 MB
    # Keepalive: ping every 10s to keep connection alive during Demucs CPU processing
    ('grpc.keepalive_time_ms',               10_000),
    ('grpc.keepalive_timeout_ms',            10_000),
    ('grpc.keepalive_permit_without_calls',  1),
    ('grpc.http2.max_pings_without_data',    0),
]


async def _get_separator_stub(addr: str):
    import grpc.aio as grpc_aio
    sep_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'separator'))
    if sep_dir not in sys.path:
        sys.path.insert(0, sep_dir)
    import separator_pb2 as pb2
    import separator_pb2_grpc as pb2_grpc
    channel = grpc_aio.insecure_channel(addr, options=_GRPC_OPTIONS)
    return pb2_grpc.SeparatorServiceStub(channel), pb2, channel


async def _get_vocalsep_stub(addr: str):
    import grpc.aio as grpc_aio
    vs_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'vocal_separator'))
    if vs_dir not in sys.path:
        sys.path.insert(0, vs_dir)
    import vocal_separator_pb2 as pb2
    import vocal_separator_pb2_grpc as pb2_grpc
    channel = grpc_aio.insecure_channel(addr, options=_GRPC_OPTIONS)
    return pb2_grpc.VocalSeparatorServiceStub(channel), pb2, channel


# ─────────────────────────────────────────────────────────────────────────────

class JobPipeline:

    def __init__(self, job_store, config):
        self.store = job_store
        self.cfg   = config

    async def run(self, job_id: str):
        """Execute the full pipeline. Never raises — marks job FAILED on error."""
        rec = await self.store.get(job_id)
        if not rec:
            logger.error("[Pipeline] job not found: %s", job_id)
            return

        cancel = rec.cancel_event
        try:
            await self._run_pipeline(rec, cancel)
        except asyncio.CancelledError:
            await self.store.update(job_id, status="CANCELLED", message="Cancelled")
        except Exception as exc:
            logger.exception("[Pipeline] job %s failed: %s", job_id, exc)
            await self.store.update(job_id, status="FAILED", error=str(exc),
                                    message=f"Pipeline error: {exc}")

    async def _run_pipeline(self, rec, cancel: asyncio.Event):
        job_id = rec.job_id

        # ── Validate ──────────────────────────────────────────────────────────
        await self.store.update(job_id, status="RUNNING", progress=2.0,
                                message="Validating file")
        if not os.path.exists(rec.file_path):
            raise FileNotFoundError(f"Input file not found: {rec.file_path}")
        if cancel.is_set():
            raise asyncio.CancelledError()

        # ── Separation ────────────────────────────────────────────────────────
        await self.store.update(job_id, progress=5.0, message="Connecting to Separator service")
        stem_entries = await self._stage_separate(rec, cancel)
        if cancel.is_set():
            raise asyncio.CancelledError()

        # ── Vocal sub-separation (optional) ───────────────────────────────────
        if rec.vocal_split:
            await self.store.update(job_id, progress=65.0, message="Separating vocals")
            vocal_stems = await self._stage_vocal_sep(rec, stem_entries, cancel)
            stem_entries.extend(vocal_stems)
        if cancel.is_set():
            raise asyncio.CancelledError()

        # ── Done ──────────────────────────────────────────────────────────────
        await self.store.update(
            job_id,
            status   = "COMPLETED",
            progress = 100.0,
            message  = "Done",
            stems    = stem_entries,
        )
        logger.info("[Pipeline] job %s COMPLETED with %d stems", job_id, len(stem_entries))

    # ── Separator (fast file-path path — no PCM transfer) ────────────────────

    async def _stage_separate(self, rec, cancel) -> list:
        """
        GPU-accelerated separation via SeparateFile RPC.
        The Separator reads the file directly — no PCM data crosses the wire.
        StemChunks stream back as each 30-second segment finishes on the GPU.
        """
        from .job_store import StemEntry

        try:
            stub, pb2, channel = await _get_separator_stub(self.cfg.separator_addr)
        except Exception as e:
            raise RuntimeError(
                f"Separator service is not reachable at {self.cfg.separator_addr}. "
                f"Start all services with ./start.sh  (error: {e})"
            )

        try:
            job_start = pb2.JobStart(
                job_id      = rec.job_id,
                file_path   = rec.file_path,          # separator reads directly
                demucs_model = rec.demucs_model or "htdemucs_6s",
                expected_stems = rec.expected_stems,
                vocal_split  = rec.vocal_split,
                segment_sec  = 30,
            )
            logger.info("[Pipeline] SeparateFile job=%s file=%s", rec.job_id, rec.file_path)

            stems_seen:            dict = {}
            total_chunks_received: int  = 0
            n_exp_stems = max(len(rec.expected_stems), 6)   # htdemucs_6s default
            expected_total: list = [0]                       # updated on first chunk

            async for stem_chunk in stub.SeparateFile(job_start, timeout=None):
                if cancel.is_set():
                    break

                stem_id     = stem_chunk.stem_id
                chunk_index = int(stem_chunk.chunk_index)
                ref         = stem_chunk.storage_ref
                start_sec   = float(stem_chunk.start_time_sec)
                dur_sec     = float(stem_chunk.duration_sec)

                if stem_id not in stems_seen:
                    stems_seen[stem_id] = StemEntry(
                        stem_id     = stem_id,
                        storage_ref = ref,
                        chunk_count = 0,
                    )
                stems_seen[stem_id].chunk_count += 1
                total_chunks_received += 1

                # Infer expected total from the chunks we've seen so far
                if expected_total[0] == 0 and len(stems_seen) >= n_exp_stems:
                    # After first full segment: n_stems seen, estimate from chunk 0
                    pass
                expected_total[0] = max(expected_total[0], total_chunks_received + 1)

                await self.store.add_stem_chunk(
                    rec.job_id, stem_id, chunk_index,
                    start_sec, dur_sec, ref,
                )

                # Progress 10→90 across all stem-chunks received
                exp = expected_total[0] or n_exp_stems
                pct = 10.0 + min(total_chunks_received / exp, 1.0) * 80.0
                await self.store.update(
                    rec.job_id, progress=pct,
                    message=f"Processing {stem_id} segment {chunk_index}",
                )

            if not stems_seen:
                raise RuntimeError("Separator returned no stems — check Separator service logs")

            return list(stems_seen.values())

        finally:
            await channel.close()

    # ── Vocal separator ───────────────────────────────────────────────────────

    async def _stage_vocal_sep(self, rec, existing_stems, cancel) -> list:
        """
        Find the vocals stem and run VocalSeparator on it.
        Raises if the VocalSeparator service is not reachable.
        """
        from .job_store import StemEntry

        vocal_stem = next(
            (s for s in existing_stems if "vocal" in s.stem_id.lower()),
            None
        )
        if not vocal_stem:
            logger.info("[Pipeline] no vocals stem found, skipping vocal sep")
            return []

        try:
            stub, pb2, channel = await _get_vocalsep_stub(self.cfg.vocalsep_addr)
        except Exception as e:
            raise RuntimeError(
                f"VocalSeparator service is not reachable at {self.cfg.vocalsep_addr}. "
                f"Start all services with ./start.sh  (error: {e})"
            )

        vocal_stems = {}
        try:
            async def _req():
                yield pb2.JobStartVocal(
                    job_id     = rec.job_id,
                    stem_chunk = pb2.StemChunk(
                        job_id      = rec.job_id,
                        stem_id     = vocal_stem.stem_id,
                        storage_ref = vocal_stem.storage_ref,
                        chunk_index = 0,
                    ),
                    mode = "HA",
                )

            async for vs_chunk in stub.SeparateVocals(
                _req(), timeout=None   # no deadline
            ):
                if cancel.is_set():
                    break
                stem_id = f"vocal_{vs_chunk.part_name}"
                if stem_id not in vocal_stems:
                    vocal_stems[stem_id] = StemEntry(
                        stem_id     = stem_id,
                        storage_ref = vs_chunk.storage_ref,
                        chunk_count = 0,
                    )
                vocal_stems[stem_id].chunk_count += 1

        finally:
            await channel.close()

        return list(vocal_stems.values())
