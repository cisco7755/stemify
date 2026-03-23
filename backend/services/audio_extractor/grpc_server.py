import asyncio
import logging
import time
import os
import sys
from typing import AsyncIterator, Optional
from concurrent import futures

import grpc
from grpc import aio as aio_grpc

from .config import get_config
from .models import JobConfig, JobState, JobStatus
from .validator import validate_upload, ValidationResult
from .decoder import probe_audio, decode_full
from .chunker import iter_chunks, compute_chunk_specs
from .wal import WriteAheadLog
from .checkpoint import CheckpointManager
from .observability import (
    jobs_started, jobs_completed, jobs_failed, active_jobs,
    first_chunk_latency, chunks_emitted, bytes_decoded,
    backpressure_events, wal_writes, wal_write_latency,
    retransmit_requests, track_latency
)

logger = logging.getLogger(__name__)

# In-memory job registry
_jobs: dict = {}
_job_configs: dict = {}
_ack_queues: dict = {}


class ExtractorServicer:
    """
    gRPC service implementation for the Audio Extractor.
    Handles job start, chunk streaming, backpressure, retransmit.
    """

    def __init__(self, wal: WriteAheadLog, checkpoint: CheckpointManager):
        self.wal = wal
        self.checkpoint = checkpoint
        self.config = get_config()

    async def StartJob(self, request, context):
        """
        Handshake: validate request, probe file, return accept/reject.
        Uses the proto JobStart -> JobAccept path.
        """
        job_id = request.job_id
        logger.info(f"[Extractor] StartJob: {job_id}")

        # Check for duplicate
        if job_id in _jobs and _jobs[job_id].status == JobStatus.RUNNING:
            logger.warning(f"[Extractor] duplicate StartJob for {job_id}")
            state = _jobs[job_id]
            from . import extractor_pb2
            return extractor_pb2.JobAccept(
                job_id=job_id,
                accepted_sample_rate=request.preferred_sample_rate or self.config.default_sample_rate,
                message=f"Job already running, {state.total_chunks} chunks estimated",
                actual_duration_sec=state.duration_sec,
                estimated_chunks=state.total_chunks,
            )

        # Store config
        cfg = JobConfig(
            job_id=job_id,
            input_path="",  # set when file provided via REST upload
            preferred_sample_rate=request.preferred_sample_rate or self.config.default_sample_rate,
            first_chunk_duration=request.first_chunk_duration or self.config.first_chunk_duration,
            chunk_duration=request.chunk_duration or self.config.default_chunk_duration,
            overlap_percent=request.overlap_percent or self.config.overlap_percent,
            expected_stems=list(request.expected_stems),
            durable_ingest=request.durable_ingest,
            config_hash=request.config_hash,
        )
        _job_configs[job_id] = cfg

        jobs_started.labels(format='unknown').inc()

        from . import extractor_pb2
        return extractor_pb2.JobAccept(
            job_id=job_id,
            accepted_sample_rate=cfg.preferred_sample_rate,
            accepted_encoding=extractor_pb2.AudioFormat.PCM_F32LE,
            message="Job accepted, awaiting file upload",
        )

    async def StreamChunks(self, request, context) -> AsyncIterator:
        """
        Main streaming RPC: decode file and stream AudioChunk messages.
        Handles backpressure via ChunkAck signals.
        """
        from . import extractor_pb2

        job_id = request.job_id
        cfg = _job_configs.get(job_id)
        if not cfg or not cfg.input_path:
            context.set_code(grpc.StatusCode.NOT_FOUND)
            context.set_details(f"Job {job_id} not found or file not uploaded")
            return

        # Validate file
        result, msg = validate_upload(cfg.input_path, self.config.max_file_size_bytes)
        if result != ValidationResult.VALID:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details(f"Validation failed: {msg}")
            jobs_failed.labels(error_code="E1001").inc()
            return

        # Probe file
        try:
            info = probe_audio(cfg.input_path)
        except Exception as e:
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"Probe failed: {e}")
            return

        # Decode full audio
        try:
            audio, sr = decode_full(cfg.input_path, cfg.preferred_sample_rate)
        except Exception as e:
            logger.error(f"[Extractor] decode failed for {job_id}: {e}")
            jobs_failed.labels(error_code="E3001").inc()
            return

        channels = audio.shape[0]
        total_samples = audio.shape[1]

        # Compute chunks
        specs = compute_chunk_specs(
            total_samples, sr,
            cfg.first_chunk_duration, cfg.chunk_duration, cfg.overlap_percent
        )
        total_chunks = len(specs)

        # Init state
        state = JobState(
            job_id=job_id,
            status=JobStatus.RUNNING,
            total_chunks=total_chunks,
            duration_sec=total_samples / sr,
        )
        _jobs[job_id] = state
        _ack_queues[job_id] = asyncio.Queue()
        active_jobs.inc()

        # Check for resume
        checkpoint = await self.checkpoint.load(job_id)
        start_idx = 0
        if checkpoint:
            start_idx = checkpoint.last_acked_chunk + 1
            logger.info(f"[Extractor] resuming {job_id} from chunk {start_idx}")
            # Replay WAL chunks first
            for wal_idx in checkpoint.wal_chunks:
                wal_chunk = self.wal.read_chunk(job_id, wal_idx)
                if wal_chunk:
                    yield extractor_pb2.AudioChunk(
                        job_id=job_id,
                        chunk_index=wal_idx,
                        start_time_sec=wal_chunk["start_time_sec"],
                        duration_sec=wal_chunk["duration_sec"],
                        format=extractor_pb2.AudioFormat(
                            sample_rate=sr,
                            channels=channels,
                            encoding=extractor_pb2.AudioFormat.PCM_F32LE,
                        ),
                        audio_data=wal_chunk["audio_data"],
                        checksum=wal_chunk["checksum"],
                        is_last=False,
                    )

        bytes_processed = 0
        job_start = time.perf_counter()

        try:
            from .chunker import extract_chunk

            for i, spec in enumerate(specs[start_idx:], start=start_idx):
                if context.cancelled():
                    logger.info(f"[Extractor] job {job_id} cancelled at chunk {i}")
                    break

                _, raw_bytes, checksum = extract_chunk(audio, spec)
                bytes_processed += len(raw_bytes)

                # Idempotency check
                should_emit = await self.checkpoint.mark_emitted(job_id, i, checksum)
                if not should_emit:
                    continue

                is_last = (i == total_chunks - 1)

                chunk_msg = extractor_pb2.AudioChunk(
                    job_id=job_id,
                    chunk_index=i,
                    start_time_sec=spec.start_time_sec,
                    duration_sec=spec.duration_sec,
                    format=extractor_pb2.AudioFormat(
                        sample_rate=sr,
                        channels=channels,
                        encoding=extractor_pb2.AudioFormat.PCM_F32LE,
                    ),
                    audio_data=raw_bytes,
                    checksum=checksum,
                    is_last=is_last,
                )

                # Track first chunk latency
                if i == 0:
                    latency = time.perf_counter() - job_start
                    first_chunk_latency.observe(latency)
                    logger.info(f"[Extractor] first chunk latency: {latency*1000:.1f}ms")

                yield chunk_msg

                state.last_emitted_chunk = i
                chunks_emitted.labels(job_id=job_id).inc()

                # Wait for ACK + handle backpressure
                try:
                    ack = await asyncio.wait_for(
                        _ack_queues[job_id].get(),
                        timeout=30.0
                    )
                    if ack.status == extractor_pb2.ChunkAck.BACKPRESSURE:
                        delay_ms = ack.recommended_delay_ms or 500
                        backpressure_events.labels(job_id=job_id).inc()
                        logger.warning(
                            f"[Extractor] backpressure at chunk {i}, buffering to WAL, delay={delay_ms}ms"
                        )

                        # Write to WAL
                        wal_start = time.perf_counter()
                        self.wal.write_chunk(
                            job_id, i, raw_bytes, checksum,
                            spec.start_time_sec, spec.duration_sec, sr, channels
                        )
                        wal_write_latency.observe(time.perf_counter() - wal_start)
                        wal_writes.labels(job_id=job_id).inc()
                        state.wal_chunks.append(i)

                        await asyncio.sleep(delay_ms / 1000.0)

                    elif ack.status == extractor_pb2.ChunkAck.ERROR:
                        logger.error(f"[Extractor] ACK ERROR at chunk {i}: {ack.message}")
                        break

                    else:  # OK
                        state.last_acked_chunk = i
                        # GC WAL for this chunk
                        if i in state.wal_chunks:
                            self.wal.delete_chunk(job_id, i)
                            state.wal_chunks.remove(i)

                except asyncio.TimeoutError:
                    logger.warning(f"[Extractor] ACK timeout at chunk {i}, continuing")

                # Checkpoint every N chunks
                if i % self.config.checkpoint_interval_chunks == 0:
                    await self.checkpoint.save(
                        state, cfg.config_hash,
                        bytes_processed, (spec.start_time_sec * 1000)
                    )

            state.status = JobStatus.COMPLETED
            jobs_completed.labels(format=info.get('format', 'unknown')).inc()
            logger.info(f"[Extractor] job {job_id} completed, {total_chunks} chunks emitted")

        except Exception as e:
            logger.exception(f"[Extractor] job {job_id} failed: {e}")
            state.status = JobStatus.FAILED
            state.error = str(e)
            jobs_failed.labels(error_code="E3001").inc()

        finally:
            active_jobs.dec()
            await self.checkpoint.save(state, cfg.config_hash, bytes_processed, 0)

    async def AckChunk(self, request, context):
        """Receive chunk acknowledgment from downstream service."""
        from . import extractor_pb2

        job_id = request.job_id
        if job_id in _ack_queues:
            await _ack_queues[job_id].put(request)

        return extractor_pb2.Empty()

    async def Retransmit(self, request, context):
        """Serve a specific chunk from WAL or re-decode."""
        from . import extractor_pb2

        job_id = request.job_id
        chunk_index = request.chunk_index
        retransmit_requests.labels(job_id=job_id).inc()

        # Try WAL first
        wal_chunk = self.wal.read_chunk(job_id, chunk_index)
        if wal_chunk:
            return extractor_pb2.AudioChunk(
                job_id=job_id,
                chunk_index=chunk_index,
                start_time_sec=wal_chunk["start_time_sec"],
                duration_sec=wal_chunk["duration_sec"],
                format=extractor_pb2.AudioFormat(
                    sample_rate=wal_chunk["sample_rate"],
                    channels=wal_chunk["channels"],
                    encoding=extractor_pb2.AudioFormat.PCM_F32LE,
                ),
                audio_data=wal_chunk["audio_data"],
                checksum=wal_chunk["checksum"],
                is_last=False,
            )

        # Re-decode from file
        cfg = _job_configs.get(job_id)
        if not cfg or not cfg.input_path:
            context.set_code(grpc.StatusCode.NOT_FOUND)
            return extractor_pb2.AudioChunk()

        try:
            audio, sr = decode_full(cfg.input_path, cfg.preferred_sample_rate)
            specs = compute_chunk_specs(
                audio.shape[1], sr,
                cfg.first_chunk_duration, cfg.chunk_duration, cfg.overlap_percent
            )

            if chunk_index >= len(specs):
                context.set_code(grpc.StatusCode.OUT_OF_RANGE)
                return extractor_pb2.AudioChunk()

            from .chunker import extract_chunk
            _, raw_bytes, checksum = extract_chunk(audio, specs[chunk_index])
            spec = specs[chunk_index]

            return extractor_pb2.AudioChunk(
                job_id=job_id,
                chunk_index=chunk_index,
                start_time_sec=spec.start_time_sec,
                duration_sec=spec.duration_sec,
                format=extractor_pb2.AudioFormat(
                    sample_rate=sr,
                    channels=audio.shape[0],
                    encoding=extractor_pb2.AudioFormat.PCM_F32LE,
                ),
                audio_data=raw_bytes,
                checksum=checksum,
                is_last=(chunk_index == len(specs) - 1),
            )
        except Exception as e:
            logger.error(f"[Extractor] retransmit re-decode failed: {e}")
            context.set_code(grpc.StatusCode.INTERNAL)
            return extractor_pb2.AudioChunk()

    async def RejectJob(self, request, context):
        """Explicitly reject a job and return reason."""
        from . import extractor_pb2

        job_id = request.job_id
        logger.info(f"[Extractor] RejectJob: {job_id}")

        # Clean up any existing state
        if job_id in _jobs:
            _jobs[job_id].status = JobStatus.FAILED
        cfg = _job_configs.get(job_id)
        if cfg and cfg.input_path and os.path.exists(cfg.input_path):
            try:
                os.unlink(cfg.input_path)
            except OSError:
                pass

        return extractor_pb2.JobReject(
            job_id=job_id,
            reason="Job explicitly rejected",
            error_code="E0001",
        )


async def serve_grpc(wal: WriteAheadLog, checkpoint: CheckpointManager, port: int) -> None:
    """Start the async gRPC server."""
    from . import extractor_pb2_grpc

    server = aio_grpc.server(
        futures.ThreadPoolExecutor(max_workers=8),
        options=[
            ('grpc.max_send_message_length', 64 * 1024 * 1024),
            ('grpc.max_receive_message_length', 64 * 1024 * 1024),
        ]
    )

    servicer = ExtractorServicer(wal, checkpoint)
    extractor_pb2_grpc.add_ExtractorServiceServicer_to_server(servicer, server)

    listen_addr = f'[::]:{port}'
    server.add_insecure_port(listen_addr)

    await server.start()
    logger.info(f"[Extractor] gRPC server started on {listen_addr}")

    try:
        await server.wait_for_termination()
    except KeyboardInterrupt:
        await server.stop(grace=5)
