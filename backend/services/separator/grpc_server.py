import asyncio
import logging
import os
import time
from concurrent import futures
from typing import AsyncIterator

import grpc
from grpc import aio as aio_grpc
import numpy as np

from .config import get_config
from .models import JobState, JobStatus, SeparatorJobConfig
from .processor import StemProcessor
from .storage import write_stem_chunk, storage_ref
from .checkpoint import CheckpointManager
from .observability import (
    chunks_processed, inference_latency, active_jobs,
    storage_write_latency, jobs_started, jobs_completed,
    jobs_failed, track_latency
)

logger = logging.getLogger(__name__)

_jobs: dict = {}
_job_configs: dict = {}


class SeparatorServicer:

    def __init__(self, processor: StemProcessor, checkpoint: CheckpointManager, output_dir: str):
        self.processor = processor
        self.checkpoint = checkpoint
        self.output_dir = output_dir
        self.config = get_config()

    async def StartJob(self, request, context):
        from . import separator_pb2
        job_id = request.job_id
        logger.info(f"[Separator] StartJob {job_id} stems={list(request.expected_stems)}")

        cfg = SeparatorJobConfig(
            job_id=job_id,
            config_hash=request.config_hash,
            preferred_sample_rate=request.preferred_sample_rate or 44100,
            expected_stems=list(request.expected_stems) or self.config.default_stems,
            vocal_split=request.vocal_split,
            demucs_model=request.demucs_model or self.config.default_model,
        )
        _job_configs[job_id] = cfg
        jobs_started.inc()

        cp = await self.checkpoint.load(job_id)
        resume_msg = f" resuming from chunk {cp['last_processed_chunk']}" if cp else ""

        return separator_pb2.JobAccept(
            job_id=job_id,
            accepted_sample_rate=cfg.preferred_sample_rate,
            accepted_encoding=separator_pb2.AudioFormat.PCM_F32LE,
            message=f"accepted{resume_msg}",
        )

    async def SeparateStream(self, request_iterator, context) -> AsyncIterator:
        from . import separator_pb2

        state: JobState = None
        cfg: SeparatorJobConfig = None
        chunk_count = 0

        try:
            async for chunk_msg in request_iterator:
                job_id = chunk_msg.job_id
                chunk_index = chunk_msg.chunk_index

                if state is None or state.job_id != job_id:
                    cfg = _job_configs.get(job_id)
                    if not cfg:
                        context.set_code(grpc.StatusCode.NOT_FOUND)
                        return
                    state = JobState(job_id=job_id, status=JobStatus.RUNNING)
                    _jobs[job_id] = state
                    active_jobs.inc()

                sr = chunk_msg.format.sample_rate or cfg.preferred_sample_rate
                ch = chunk_msg.format.channels or 2

                # Run separation in thread pool (CPU-bound)
                try:
                    with track_latency(inference_latency.labels(model_name=cfg.demucs_model)):
                        stem_results = await asyncio.get_event_loop().run_in_executor(
                            None,
                            self.processor.separate,
                            job_id, chunk_index,
                            bytes(chunk_msg.audio_data), sr, ch,
                            cfg.expected_stems, cfg.vocal_split,
                        )
                except Exception as e:
                    logger.error(f"[Separator] separation error chunk {chunk_index}: {e}")
                    jobs_failed.labels(reason="inference_error").inc()
                    continue

                # Write all stems in parallel (each ffmpeg call is blocking — run in executor)
                loop = asyncio.get_event_loop()

                async def _write(sid, arr, sr):
                    t0 = time.perf_counter()
                    p, cs = await loop.run_in_executor(
                        None, write_stem_chunk,
                        self.output_dir, job_id, sid, chunk_index, arr, sr
                    )
                    storage_write_latency.observe(time.perf_counter() - t0)
                    return sid, arr, sr, p, cs

                write_tasks = [
                    _write(sid, arr, sr)
                    for sid, (arr, sr) in stem_results.items()
                ]
                write_outputs = await asyncio.gather(*write_tasks, return_exceptions=True)

                for out in write_outputs:
                    if isinstance(out, Exception):
                        logger.error(f"[Separator] write failed chunk {chunk_index}: {out}")
                        continue
                    stem_id, audio_arr, stem_sr, path, checksum = out

                    ref = storage_ref(self.output_dir, job_id, stem_id, chunk_index)
                    await self.checkpoint.publish_chunk_ready(
                        job_id, stem_id, chunk_index, ref, checksum, chunk_msg.is_last
                    )
                    chunks_processed.labels(stem_id=stem_id).inc()

                    yield separator_pb2.StemChunk(
                        job_id=job_id,
                        chunk_index=chunk_index,
                        stem_id=stem_id,
                        start_time_sec=chunk_msg.start_time_sec,
                        duration_sec=chunk_msg.duration_sec,
                        format=separator_pb2.AudioFormat(
                            sample_rate=stem_sr,
                            channels=int(audio_arr.shape[0]),
                            encoding=separator_pb2.AudioFormat.PCM_F32LE,
                        ),
                        storage_ref=ref,
                        checksum=checksum,
                        is_last=chunk_msg.is_last,
                    )

                state.last_processed_chunk = chunk_index
                state.chunks_completed.append(chunk_index)
                chunk_count += 1

                if chunk_count % self.config.checkpoint_interval_chunks == 0:
                    await self.checkpoint.save(job_id, chunk_index, cfg.config_hash)

                if chunk_msg.is_last:
                    state.status = JobStatus.COMPLETED
                    jobs_completed.inc()
                    logger.info(f"[Separator] {job_id} done, {chunk_count} chunks")
                    break

        except Exception as e:
            logger.exception(f"[Separator] stream error: {e}")
            if state:
                state.status = JobStatus.FAILED
                state.error = str(e)
            jobs_failed.labels(reason="stream_error").inc()
        finally:
            if state:
                active_jobs.dec()

    # ── Fast path: file-based separation (no PCM transfer) ───────────────────

    async def SeparateFile(self, request, context) -> AsyncIterator:
        """
        GPU-accelerated separation — no PCM transfer, true per-segment streaming.

        Reads the audio file in per-segment slices (handles 2 GB+ files without
        loading everything into RAM), runs Demucs on MPS/CUDA/CPU, writes all
        stem OGGs in parallel, then immediately yields StemChunks so the
        Orchestrator can forward them to the frontend before the next segment
        starts inference.
        """
        import soundfile as sf
        from . import separator_pb2

        job_id      = request.job_id
        file_path   = request.file_path
        segment_sec = request.segment_sec or 30

        if not file_path:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("file_path is required for SeparateFile")
            return
        if not os.path.exists(file_path):
            context.set_code(grpc.StatusCode.NOT_FOUND)
            context.set_details(f"File not found: {file_path}")
            return

        logger.info("[Separator] SeparateFile job=%s file=%s", job_id, file_path)
        state = JobState(job_id=job_id, status=JobStatus.RUNNING)
        _jobs[job_id] = state
        active_jobs.inc()
        jobs_started.inc()

        try:
            loop = asyncio.get_event_loop()

            # ── 1. Read file metadata (no full load) ──────────────────────────
            def _info():
                with sf.SoundFile(file_path) as f:
                    return f.samplerate, f.frames, f.channels

            sr, total_frames, channels = await loop.run_in_executor(None, _info)
            segment_samples = segment_sec * sr
            n_segments = max(1, (total_frames + segment_samples - 1) // segment_samples)

            logger.info("[Separator] %d segments × %ds  sr=%d  total=%.1fs",
                        n_segments, segment_sec, sr, total_frames / sr)

            # ── 2. Process each segment one at a time, stream immediately ─────
            for seg_idx in range(n_segments):
                start_frame = seg_idx * segment_samples
                frames_to_read = min(segment_samples, total_frames - start_frame)
                start_sec = start_frame / sr
                is_last   = (seg_idx == n_segments - 1)

                # Read only this segment from disk
                def _read_seg(start=start_frame, n=frames_to_read):
                    with sf.SoundFile(file_path) as f:
                        f.seek(start)
                        data = f.read(n, dtype="float32", always_2d=True)
                    return data.T, sr   # [channels, samples]

                segment, seg_sr = await loop.run_in_executor(None, _read_seg)
                dur_sec = segment.shape[1] / seg_sr

                # GPU inference
                stem_results = await loop.run_in_executor(
                    None, self.processor._run_segment, segment, seg_sr
                )
                logger.info("[Separator] segment %d/%d done — %s",
                            seg_idx + 1, n_segments, list(stem_results.keys()))

                # Write all stems in parallel (ffmpeg OGG conversion)
                async def _write(sid, arr, isr, idx=seg_idx):
                    t0 = time.perf_counter()
                    p, cs = await loop.run_in_executor(
                        None, write_stem_chunk,
                        self.output_dir, job_id, sid, idx, arr, isr
                    )
                    storage_write_latency.observe(time.perf_counter() - t0)
                    return sid, arr, isr, p, cs

                write_outputs = await asyncio.gather(
                    *[_write(sid, arr, isr) for sid, (arr, isr) in stem_results.items()],
                    return_exceptions=True,
                )

                # Yield StemChunks immediately — Orchestrator gets them now
                for out in write_outputs:
                    if isinstance(out, Exception):
                        logger.error("[Separator] write error seg %d: %s", seg_idx, out)
                        continue

                    stem_id, audio_arr, stem_sr, path, checksum = out
                    ref = storage_ref(self.output_dir, job_id, stem_id, seg_idx)

                    await self.checkpoint.publish_chunk_ready(
                        job_id, stem_id, seg_idx, ref, checksum, is_last
                    )
                    chunks_processed.labels(stem_id=stem_id).inc()

                    yield separator_pb2.StemChunk(
                        job_id         = job_id,
                        chunk_index    = seg_idx,
                        stem_id        = stem_id,
                        start_time_sec = start_sec,
                        duration_sec   = dur_sec,
                        format         = separator_pb2.AudioFormat(
                            sample_rate = stem_sr,
                            channels    = int(audio_arr.shape[0]),
                            encoding    = separator_pb2.AudioFormat.PCM_F32LE,
                        ),
                        storage_ref    = ref,
                        checksum       = checksum,
                        is_last        = is_last,
                    )

                state.last_processed_chunk = seg_idx
                state.chunks_completed.append(seg_idx)

            state.status = JobStatus.COMPLETED
            jobs_completed.inc()
            logger.info("[Separator] SeparateFile job=%s DONE", job_id)

        except Exception as e:
            logger.exception("[Separator] SeparateFile error: %s", e)
            state.status = JobStatus.FAILED
            state.error = str(e)
            jobs_failed.labels(reason="file_sep_error").inc()
        finally:
            active_jobs.dec()


async def serve_grpc(processor: StemProcessor, checkpoint: CheckpointManager,
                     output_dir: str, port: int) -> None:
    from . import separator_pb2_grpc
    server = aio_grpc.server(
        futures.ThreadPoolExecutor(max_workers=4),
        options=[
            ('grpc.max_send_message_length',             200 * 1024 * 1024),
            ('grpc.max_receive_message_length',          200 * 1024 * 1024),
            # Keepalive: keep connection alive during long CPU-bound Demucs inference
            ('grpc.keepalive_time_ms',                   15_000),
            ('grpc.keepalive_timeout_ms',                10_000),
            ('grpc.keepalive_permit_without_calls',      1),
            ('grpc.http2.max_pings_without_data',        0),
            ('grpc.http2.min_ping_interval_without_data_ms', 5_000),
            # Never close long-running connections (INT32_MAX = ~24 days)
            ('grpc.max_connection_idle_ms',              2_147_483_647),
            ('grpc.max_connection_age_ms',               2_147_483_647),
            ('grpc.max_connection_age_grace_ms',         2_147_483_647),
            ('grpc.client_idle_timeout_ms',              2_147_483_647),
        ]
    )
    servicer = SeparatorServicer(processor, checkpoint, output_dir)
    separator_pb2_grpc.add_SeparatorServiceServicer_to_server(servicer, server)
    server.add_insecure_port(f'[::]:{port}')
    await server.start()
    logger.info(f"[Separator] gRPC on :{port}")
    try:
        await server.wait_for_termination()
    except KeyboardInterrupt:
        await server.stop(grace=5)
