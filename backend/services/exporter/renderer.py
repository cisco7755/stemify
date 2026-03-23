"""
renderer.py
-----------
Core render pipeline for the Exporter service.

For each render job:
  1. Load stem audio from storage refs (per StemRenderConfig)
  2. Split into chunks (aligned to chunk_overlap_ms boundaries)
  3. Apply per-stem DSP via mixer.py
  4. Overlap-add mix all stems
  5. Apply master chain
  6. Encode each chunk to a temp WAV
  7. Checkpoint every N chunks
  8. Yield RenderProgress after each chunk
  9. Assemble final file (concatenate + optional video remux)

The renderer runs in a thread (run_in_executor) so it does not block
the asyncio event loop.  Progress updates are posted to an asyncio.Queue
consumed by the gRPC / SSE layer.
"""
import asyncio
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import AsyncIterator, Dict, List, Optional, Callable, Any

import numpy as np

from .config  import get_config
from .dsp     import process_stem
from .mixer   import OverlapAddMixer, StemChunk, MasterParams, mix_stem_chunk, sum_stems, apply_master_chain
from .encoder import encode_chunk, encode_final
from .storage import load_audio

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class StemRenderSpec:
    stem_id:           str
    storage_ref:       str
    gain_db:           float = 0.0
    muted:             bool  = False
    pan:               float = 0.0
    pitch_semitones:   float = 0.0
    tempo_factor:      float = 1.0
    preserve_formants: bool  = False
    eq_bands:          list  = field(default_factory=list)
    reverb_mix:        float = 0.0
    delay_time_ms:     float = 0.0
    delay_feedback:    float = 0.0
    fade_in_ms:        float = 0.0
    fade_out_ms:       float = 0.0


@dataclass
class RenderSpec:
    render_id:           str
    job_id:              str
    stems:               List[StemRenderSpec]
    master:              MasterParams
    output_format:       str   = "wav"
    output_sample_rate:  int   = 44100
    output_bit_depth:    int   = 24
    chunk_overlap_ms:    int   = 50
    video_source_ref:    str   = ""
    stream_progressive:  bool  = True
    checkpoint_interval: int   = 10


@dataclass
class ProgressUpdate:
    render_id:    str
    chunk_index:  int
    total_chunks: int
    progress_pct: float
    stage:        str
    output_ref:   str = ""
    is_final:     bool = False
    error:        str = ""


# ─────────────────────────────────────────────────────────────────────────────

class Renderer:
    """
    Synchronous renderer — runs inside run_in_executor.
    Posts ProgressUpdate objects to `progress_queue` (asyncio.Queue).
    """

    def __init__(
        self,
        spec:           RenderSpec,
        progress_queue: asyncio.Queue,
        cancel_event:   asyncio.Event,
        checkpoint_fn:  Optional[Callable] = None,
    ):
        self.spec           = spec
        self.queue          = progress_queue
        self.cancel         = cancel_event
        self.checkpoint_fn  = checkpoint_fn
        self.cfg            = get_config()
        self._loop          = None

    # ── entry point (called in executor) ─────────────────────────────────────

    def run(self, loop: asyncio.AbstractEventLoop) -> Optional[str]:
        """
        Execute full render pipeline.

        Parameters
        ----------
        loop : the asyncio event loop (needed to post to queue from thread)

        Returns
        -------
        output_path on success, None on failure/cancel
        """
        self._loop = loop
        spec = self.spec
        cfg  = self.cfg

        out_dir = os.path.join(cfg.output_dir, spec.job_id, spec.render_id)
        os.makedirs(out_dir, exist_ok=True)

        try:
            # 1. Load all stem audio
            self._post(ProgressUpdate(spec.render_id, 0, 0, 0.0, "loading"))
            stem_audios = self._load_stems()

            if not stem_audios:
                raise RuntimeError("No stems loaded — check storage refs")

            # Determine common sr and total length
            sr = spec.output_sample_rate or list(stem_audios.values())[0][1]
            max_samples = max(a.shape[1] for a, _ in stem_audios.values())

            # 2. Calculate chunk boundaries
            chunk_size_n = int(sr * 5.0)   # 5-second chunks
            overlap_n    = int(sr * spec.chunk_overlap_ms / 1000.0)
            step_n       = chunk_size_n - overlap_n

            starts = list(range(0, max_samples, step_n))
            total_chunks = len(starts)

            # 3. Overlap-add mixer
            oa_mixer   = OverlapAddMixer(sr, overlap_ms=spec.chunk_overlap_ms)
            chunk_paths: List[str] = []

            for chunk_idx, start_n in enumerate(starts):
                if self.cancel.is_set():
                    logger.info("[Renderer] cancelled at chunk %d", chunk_idx)
                    return None

                end_n = min(start_n + chunk_size_n, max_samples)

                # 4. Slice each stem for this chunk
                stem_chunks = []
                for s in spec.stems:
                    audio_full, _sr = stem_audios.get(s.stem_id, (np.zeros((2, 0), np.float32), sr))
                    # Resample if sr mismatch
                    a = audio_full[:, start_n:end_n] if audio_full.shape[1] > start_n else np.zeros((2, 0), np.float32)
                    stem_chunks.append(StemChunk(
                        stem_id           = s.stem_id,
                        audio             = a,
                        sr                = sr,
                        chunk_index       = chunk_idx,
                        gain_db           = s.gain_db,
                        muted             = s.muted,
                        pan               = s.pan,
                        pitch_semitones   = s.pitch_semitones,
                        tempo_factor      = s.tempo_factor,
                        preserve_formants = s.preserve_formants,
                        eq_bands          = s.eq_bands,
                        reverb_mix        = s.reverb_mix,
                        delay_time_ms     = s.delay_time_ms,
                        delay_feedback    = s.delay_feedback,
                        fade_in_ms        = s.fade_in_ms if chunk_idx == 0 else 0.0,
                        fade_out_ms       = s.fade_out_ms if chunk_idx == total_chunks - 1 else 0.0,
                    ))

                # 5. Mix + master chain
                mixed = oa_mixer.add_chunk(stem_chunks, spec.master)

                # 6. Encode chunk
                chunk_path = os.path.join(out_dir, f"chunk_{chunk_idx:06d}.wav")
                encode_chunk(mixed, sr, chunk_path, "wav", spec.output_bit_depth)
                chunk_paths.append(chunk_path)

                progress_pct = (chunk_idx + 1) / total_chunks * 90.0
                output_ref   = f"local://{chunk_path}" if spec.stream_progressive else ""

                # 7. Checkpoint
                if self.checkpoint_fn and (chunk_idx + 1) % spec.checkpoint_interval == 0:
                    asyncio.run_coroutine_threadsafe(
                        self.checkpoint_fn(chunk_idx, chunk_paths),
                        loop,
                    )

                self._post(ProgressUpdate(
                    render_id    = spec.render_id,
                    chunk_index  = chunk_idx,
                    total_chunks = total_chunks,
                    progress_pct = progress_pct,
                    stage        = "mixing",
                    output_ref   = output_ref,
                ))

            # 8. Assemble final file
            self._post(ProgressUpdate(spec.render_id, total_chunks - 1, total_chunks, 95.0, "encoding"))

            ext   = spec.output_format.lower()
            final_path = os.path.join(out_dir, f"render_{spec.render_id}.{ext}")
            video_src  = spec.video_source_ref if spec.video_source_ref else None

            encode_final(chunk_paths, final_path, sr, ext, spec.output_bit_depth, video_src)

            # Clean up chunk files
            for p in chunk_paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass

            self._post(ProgressUpdate(
                render_id    = spec.render_id,
                chunk_index  = total_chunks,
                total_chunks = total_chunks,
                progress_pct = 100.0,
                stage        = "done",
                output_ref   = f"local://{final_path}",
                is_final     = True,
            ))
            return final_path

        except Exception as exc:
            logger.exception("[Renderer] render failed: %s", exc)
            self._post(ProgressUpdate(
                render_id    = spec.render_id,
                chunk_index  = 0,
                total_chunks = 0,
                progress_pct = 0.0,
                stage        = "error",
                is_final     = True,
                error        = str(exc),
            ))
            return None

    # ── helpers ───────────────────────────────────────────────────────────────

    def _load_stems(self) -> Dict[str, tuple]:
        """Returns { stem_id: (audio_np, sr) } for all non-muted stems."""
        result = {}
        sr_target = self.spec.output_sample_rate or 44100
        for s in self.spec.stems:
            if s.muted:
                continue
            try:
                audio, sr = load_audio(s.storage_ref, sr_target)
                result[s.stem_id] = (audio, sr)
                logger.info("[Renderer] loaded stem=%s  shape=%s  sr=%d",
                            s.stem_id, audio.shape, sr)
            except Exception as e:
                logger.warning("[Renderer] could not load stem %s: %s", s.stem_id, e)
        return result

    def _post(self, update: ProgressUpdate):
        """Thread-safe post to the asyncio progress queue."""
        if self._loop:
            asyncio.run_coroutine_threadsafe(self.queue.put(update), self._loop)


# ─────────────────────────────────────────────────────────────────────────────

class RenderManager:
    """
    Manages active renders; supports cancellation.
    Keyed by render_id.
    """

    def __init__(self):
        self._renders: Dict[str, asyncio.Event] = {}   # render_id → cancel Event

    def start(self, render_id: str) -> asyncio.Event:
        ev = asyncio.Event()
        self._renders[render_id] = ev
        return ev

    def cancel(self, render_id: str) -> bool:
        ev = self._renders.get(render_id)
        if ev:
            ev.set()
            return True
        return False

    def done(self, render_id: str):
        self._renders.pop(render_id, None)

    def is_active(self, render_id: str) -> bool:
        ev = self._renders.get(render_id)
        return ev is not None and not ev.is_set()


_manager = RenderManager()


def get_render_manager() -> RenderManager:
    return _manager
