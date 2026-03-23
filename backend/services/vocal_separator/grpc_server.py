import asyncio
import logging
import time
from concurrent import futures
from typing import AsyncIterator

import grpc
from grpc import aio as aio_grpc

from .config import get_config
from .models import JobState, JobStatus, VocalJobConfig
from .processor import VocalProcessor
from .storage import write_vocal_chunk, storage_ref
from .checkpoint import CheckpointManager
from .observability import (
    chunks_processed, inference_latency, active_jobs,
    jobs_started, jobs_completed, jobs_failed, track_latency
)

logger = logging.getLogger(__name__)

_jobs: dict = {}
_job_configs: dict = {}


class VocalSeparatorServicer:

    def __init__(self, processor: VocalProcessor, checkpoint: CheckpointManager, output_dir: str):
        self.processor = processor
        self.checkpoint = checkpoint
        self.output_dir = output_dir
        self.config = get_config()

    async def StartJob(self, request, context):
        from . import vocal_separator_pb2
        job_id = request.job_id
        logger.info(f"[VocalSep] StartJob {job_id} mode={request.mode} parts={list(request.expected_vocal_parts)}")

        cfg = VocalJobConfig(
            job_id=job_id,
            config_hash=request.config_hash,
            mode=request.mode or self.config.default_mode,
            preferred_sample_rate=request.preferred_sample_rate or 44100,
            expected_vocal_parts=list(request.expected_vocal_parts) or self.config.supported_parts,
            model_tag=request.model_tag or "default",
        )
        _job_configs[job_id] = cfg
        jobs_started.inc()

        return vocal_separator_pb2.VocalAccept(
            job_id=job_id,
            accepted_sample_rate=cfg.preferred_sample_rate,
            accepted_mode=cfg.mode,
            message="accepted",
        )

    async def SeparateVocals(self, request_iterator, context) -> AsyncIterator:
        from . import vocal_separator_pb2

        state: JobState = None
        cfg: VocalJobConfig = None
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

                # Get audio data — either inline bytes or load from storage_ref
                audio_bytes = bytes(chunk_msg.audio_data)
                if not audio_bytes and chunk_msg.storage_ref:
                    ref_path = chunk_msg.storage_ref.replace("local://", "")
                    try:
                        import soundfile as sf
                        import numpy as np
                        audio_arr, sr = sf.read(ref_path, dtype='float32')
                        if audio_arr.ndim == 1:
                            audio_arr = audio_arr[:, np.newaxis]
                        audio_bytes = audio_arr.astype('float32').tobytes()
                        ch = audio_arr.shape[1] if audio_arr.ndim == 2 else 1
                    except Exception as e:
                        logger.error(f"[VocalSep] cannot load from storage_ref: {e}")
                        continue

                # Run vocal separation in a thread pool to avoid blocking the event loop
                try:
                    with track_latency(inference_latency):
                        part_results = await asyncio.get_event_loop().run_in_executor(
                            None,
                            self.processor.separate,
                            job_id, chunk_index,
                            audio_bytes, sr, ch,
                            cfg.expected_vocal_parts, cfg.mode,
                        )
                except Exception as e:
                    logger.error(f"[VocalSep] separation error chunk {chunk_index}: {e}")
                    jobs_failed.labels(reason="separation_error").inc()
                    continue

                # Write each vocal part to local storage and yield a VocalStemChunk
                for part_name, (audio_arr, part_sr) in part_results.items():
                    try:
                        path, checksum = write_vocal_chunk(
                            self.output_dir, job_id, part_name, chunk_index, audio_arr, part_sr
                        )
                    except Exception as e:
                        logger.error(f"[VocalSep] write failed for part '{part_name}': {e}")
                        continue

                    ref = storage_ref(self.output_dir, job_id, part_name, chunk_index)
                    await self.checkpoint.publish_chunk_ready(
                        job_id, part_name, chunk_index, ref, checksum, chunk_msg.is_last
                    )
                    chunks_processed.labels(vocal_part=part_name).inc()

                    yield vocal_separator_pb2.VocalStemChunk(
                        job_id=job_id,
                        chunk_index=chunk_index,
                        vocal_part=part_name,
                        start_time_sec=chunk_msg.start_time_sec,
                        duration_sec=chunk_msg.duration_sec,
                        format=vocal_separator_pb2.AudioFormat(
                            sample_rate=part_sr,
                            channels=int(audio_arr.shape[0]),
                            encoding=vocal_separator_pb2.AudioFormat.PCM_F32LE,
                        ),
                        storage_ref=ref,
                        checksum=checksum,
                        is_last=chunk_msg.is_last,
                    )

                state.last_processed_chunk = chunk_index
                chunk_count += 1

                if chunk_count % self.config.checkpoint_interval_chunks == 0:
                    await self.checkpoint.save(job_id, chunk_index, cfg.config_hash)

                if chunk_msg.is_last:
                    state.status = JobStatus.COMPLETED
                    jobs_completed.inc()
                    logger.info(f"[VocalSep] job {job_id} completed after {chunk_count} chunks")
                    break

        except Exception as e:
            logger.exception(f"[VocalSep] stream error: {e}")
            if state:
                state.status = JobStatus.FAILED
                state.error = str(e)
            jobs_failed.labels(reason="stream_error").inc()
        finally:
            if state:
                active_jobs.dec()


async def serve_grpc(processor: VocalProcessor, checkpoint: CheckpointManager,
                     output_dir: str, port: int) -> None:
    from . import vocal_separator_pb2_grpc
    server = aio_grpc.server(
        futures.ThreadPoolExecutor(max_workers=4),
        options=[
            ('grpc.max_send_message_length', 64 * 1024 * 1024),
            ('grpc.max_receive_message_length', 64 * 1024 * 1024),
        ]
    )
    servicer = VocalSeparatorServicer(processor, checkpoint, output_dir)
    vocal_separator_pb2_grpc.add_VocalSeparatorServiceServicer_to_server(servicer, server)
    server.add_insecure_port(f'[::]:{port}')
    await server.start()
    logger.info(f"[VocalSep] gRPC server listening on :{port}")
    try:
        await server.wait_for_termination()
    except KeyboardInterrupt:
        await server.stop(grace=5)
