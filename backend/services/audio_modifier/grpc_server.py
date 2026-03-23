import asyncio
import logging
import time
import os
from concurrent import futures
from typing import AsyncIterator, Optional

import grpc
from grpc import aio as aio_grpc
import numpy as np
import soundfile as sf
import xxhash

from .config import get_config
from .models import ConfigSnapshot, StemConfig, EQBandConfig, Session
from .cache import AudioCache
from .dsp import process_stem
from .session_manager import (
    create_session, get_session, get_session_by_job,
    apply_delta, get_active_config, close_session, _sessions
)
from .observability import (
    active_sessions, sessions_created, chunks_processed,
    process_latency, cache_hits, cache_misses, config_deltas_applied,
    track_latency
)

logger = logging.getLogger(__name__)

_cache: Optional[AudioCache] = None


def _load_audio_from_ref(storage_ref: str) -> Optional[tuple]:
    """Load audio from local storage_ref (local://path)."""
    path = storage_ref.replace("local://", "")
    if not os.path.exists(path):
        return None
    try:
        audio, sr = sf.read(path, dtype='float32')
        if audio.ndim == 1:
            audio = audio[np.newaxis, :]
        else:
            audio = audio.T
        return audio, sr
    except Exception as e:
        logger.error(f"[Modifier] failed to load {path}: {e}")
        return None


def _proto_to_stem_config(proto_cfg) -> StemConfig:
    """Convert protobuf StemConfig to model StemConfig."""
    eq_bands = []
    for band in proto_cfg.eq_bands:
        type_map = {0: "low_shelf", 1: "peak", 2: "high_shelf"}
        eq_bands.append(EQBandConfig(
            type=type_map.get(band.type, "peak"),
            frequency_hz=band.frequency_hz,
            gain_db=band.gain_db,
            q_factor=band.q_factor,
        ))
    return StemConfig(
        stem_id=proto_cfg.stem_id,
        gain_db=proto_cfg.gain_db,
        muted=proto_cfg.muted,
        pan=proto_cfg.pan,
        pitch_semitones=proto_cfg.pitch_semitones,
        tempo_factor=proto_cfg.tempo_factor if proto_cfg.tempo_factor > 0 else 1.0,
        preserve_formants=proto_cfg.preserve_formants,
        eq_bands=eq_bands,
        reverb_mix=proto_cfg.reverb_mix,
        delay_time_ms=proto_cfg.delay_time_ms,
        delay_feedback=proto_cfg.delay_feedback,
    )


class ModifierServicer:

    def __init__(self, cache: AudioCache):
        self.cache = cache
        self.config = get_config()

    async def CreateSession(self, request, context):
        from . import modifier_pb2
        session_id = request.session_id
        job_id = request.job_id

        stems = {}
        for proto_stem in request.initial_config.stems:
            stems[proto_stem.stem_id] = _proto_to_stem_config(proto_stem)

        config_hash = ConfigSnapshot.compute_hash(stems)
        snapshot = ConfigSnapshot(config_hash=config_hash, stems=stems)
        create_session(session_id, job_id, snapshot)
        sessions_created.inc()
        active_sessions.inc()

        logger.info(f"[Modifier] session created: {session_id} job={job_id} stems={list(stems.keys())}")
        return modifier_pb2.SessionResponse(session_id=session_id, success=True, message="created")

    async def ApplyDelta(self, request, context):
        from . import modifier_pb2

        session = get_session(request.session_id)
        current_chunk = 0
        if session:
            # Find latest chunk being processed (approximate)
            current_chunk = 0  # will apply at next chunk

        new_hash = apply_delta(
            request.session_id, request.stem_id, request.field, request.value, current_chunk
        )
        config_deltas_applied.labels(field=request.field).inc()

        if new_hash:
            # Invalidate cache for this stem
            session = get_session(request.session_id)
            if session:
                self.cache.invalidate_stem(session.job_id, request.stem_id)

        return modifier_pb2.Ack(
            success=new_hash is not None,
            message=f"delta staged, new hash={new_hash}"
        )

    async def ProcessChunk(self, request, context):
        from . import modifier_pb2

        job_id = request.job_id
        stem_id = request.stem_id
        chunk_index = request.chunk_index
        config_hash = request.config_hash

        # Get session config
        session = get_session_by_job(job_id)
        if not session:
            # Create a default passthrough session
            snapshot = ConfigSnapshot(
                config_hash="passthrough",
                stems={stem_id: StemConfig(stem_id=stem_id)}
            )
            create_session(f"auto_{job_id}", job_id, snapshot)
            session = get_session_by_job(job_id)

        active_config = get_active_config(session.session_id, chunk_index)
        stem_cfg = active_config.stems.get(stem_id, StemConfig(stem_id=stem_id))
        effective_hash = active_config.config_hash

        # Check cache
        cached = self.cache.get(job_id, stem_id, chunk_index, effective_hash)
        if cached is not None:
            audio, sr = cached
            cache_hits.labels(tier="L1+L2").inc()
            chunks_processed.labels(stem_id=stem_id, cached="true").inc()
            raw_bytes = audio.T.tobytes() if audio.ndim == 2 else audio.tobytes()
            checksum = xxhash.xxh64(raw_bytes).hexdigest()
            return modifier_pb2.ModifiedChunk(
                job_id=job_id, stem_id=stem_id, chunk_index=chunk_index,
                format=modifier_pb2.AudioFormat(sample_rate=sr, channels=audio.shape[0]),
                audio_data=raw_bytes, checksum=checksum,
                config_hash=effective_hash, is_cached=True,
            )

        # Load raw audio from storage_ref
        cache_misses.inc()
        if not request.storage_ref:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("No storage_ref provided and no cached audio")
            return modifier_pb2.ModifiedChunk()

        loaded = _load_audio_from_ref(request.storage_ref)
        if loaded is None:
            context.set_code(grpc.StatusCode.NOT_FOUND)
            context.set_details(f"Cannot load audio from {request.storage_ref}")
            return modifier_pb2.ModifiedChunk()

        audio, sr = loaded

        # Apply DSP
        with track_latency(process_latency.labels(stem_id=stem_id)):
            processed = await asyncio.get_event_loop().run_in_executor(
                None,
                process_stem,
                audio, sr,
                stem_cfg.gain_db, stem_cfg.muted, stem_cfg.pan,
                stem_cfg.pitch_semitones, stem_cfg.tempo_factor, stem_cfg.preserve_formants,
                stem_cfg.eq_bands, stem_cfg.reverb_mix,
                stem_cfg.delay_time_ms, stem_cfg.delay_feedback,
            )

        # Cache result
        self.cache.put(job_id, stem_id, chunk_index, effective_hash, processed, sr)
        chunks_processed.labels(stem_id=stem_id, cached="false").inc()

        raw_bytes = processed.T.tobytes() if processed.ndim == 2 else processed.tobytes()
        checksum = xxhash.xxh64(raw_bytes).hexdigest()

        return modifier_pb2.ModifiedChunk(
            job_id=job_id, stem_id=stem_id, chunk_index=chunk_index,
            format=modifier_pb2.AudioFormat(sample_rate=sr, channels=int(processed.shape[0])),
            audio_data=raw_bytes, checksum=checksum,
            config_hash=effective_hash, is_cached=False,
        )

    async def StreamModifiedChunks(self, request_iterator, context) -> AsyncIterator:
        async for req in request_iterator:
            result = await self.ProcessChunk(req, context)
            if context.cancelled():
                break
            yield result

    async def SaveSession(self, request, context) -> AsyncIterator:
        from . import modifier_pb2
        session = get_session(request.session_id)
        if not session:
            yield modifier_pb2.SaveProgress(
                session_id=request.session_id, status="failed"
            )
            return

        stem_ids = list(request.stem_ids) or list(session.config.stems.keys())
        prefix = request.storage_prefix or f"/tmp/modifier_save/{session.job_id}"
        os.makedirs(prefix, exist_ok=True)

        for stem_id in stem_ids:
            # Enumerate cached chunks and save them
            chunks_saved = 0
            stem_cfg = session.config.stems.get(stem_id, StemConfig(stem_id=stem_id))
            # Find all cached entries for this stem
            chunk_index = 0
            while True:
                cached = self.cache.get(session.job_id, stem_id, chunk_index, session.config.config_hash)
                if cached is None:
                    break
                audio, sr = cached
                out_path = os.path.join(prefix, f"{stem_id}_chunk_{chunk_index:05d}.wav")
                sf.write(out_path, audio.T, sr, subtype='FLOAT')
                chunks_saved += 1
                chunk_index += 1

            yield modifier_pb2.SaveProgress(
                session_id=request.session_id,
                stem_id=stem_id,
                chunks_saved=chunks_saved,
                total_chunks=chunks_saved,
                progress_percent=100.0,
                status="completed",
            )

    async def ClearCache(self, request, context):
        from . import modifier_pb2
        session = get_session(request.session_id)
        if session:
            for stem_id in session.config.stems:
                self.cache.invalidate_stem(session.job_id, stem_id)
        return modifier_pb2.Ack(success=True, message="cache cleared")


async def serve_grpc(cache: AudioCache, port: int) -> None:
    from . import modifier_pb2_grpc
    server = aio_grpc.server(
        futures.ThreadPoolExecutor(max_workers=8),
        options=[
            ('grpc.max_send_message_length', 64 * 1024 * 1024),
            ('grpc.max_receive_message_length', 64 * 1024 * 1024),
        ]
    )
    servicer = ModifierServicer(cache)
    modifier_pb2_grpc.add_ModifierServiceServicer_to_server(servicer, server)
    server.add_insecure_port(f'[::]:{port}')
    await server.start()
    logger.info(f"[Modifier] gRPC on :{port}")
    try:
        await server.wait_for_termination()
    except KeyboardInterrupt:
        await server.stop(grace=5)
