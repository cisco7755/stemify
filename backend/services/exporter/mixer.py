"""
mixer.py
--------
Overlap-add stem mixer and master chain for the Exporter service.

Strategy
--------
1.  Each stem's audio is DSP-processed (dsp.py) independently.
2.  Stems are summed into a master mix buffer (overlap-add at chunk boundaries).
3.  Master chain is applied: normalize → compress → limit → dither.
4.  The result is a list of (chunk_audio, start_sample) tuples ready for encoding.

Overlap-add
-----------
Consecutive chunks share `overlap_samples` at their boundary.  The overlapping
region is cross-faded using a Hann window half (rising on incoming chunk,
falling on the outgoing chunk) so there are no clicks at chunk seams.
"""
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import numpy as np

from .dsp import (
    process_stem,
    apply_normalize,
    apply_compressor,
    apply_limiter,
    apply_dither,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class StemChunk:
    stem_id:      str
    audio:        np.ndarray   # (2, N) float32
    sr:           int
    chunk_index:  int
    # DSP params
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
class MasterParams:
    output_gain_db:       float = 0.0
    normalize:            bool  = True
    limiter_ceiling_db:   float = -1.0
    compress:             bool  = True
    compressor_threshold: float = -18.0
    compressor_ratio:     float = 4.0
    dither:               bool  = False
    bit_depth:            int   = 24


# ─────────────────────────────────────────────────────────────────────────────

def _hann_crossfade(overlap: int) -> Tuple[np.ndarray, np.ndarray]:
    """Return (fade_out, fade_in) arrays of length `overlap`."""
    window   = np.hanning(overlap * 2).astype(np.float32)
    fade_in  = window[:overlap]
    fade_out = window[overlap:]
    return fade_out, fade_in


def mix_stem_chunk(stem_chunk: StemChunk) -> np.ndarray:
    """Apply DSP chain to one stem chunk, return (2, N) float32."""
    return process_stem(
        stem_chunk.audio,
        stem_chunk.sr,
        gain_db           = stem_chunk.gain_db,
        muted             = stem_chunk.muted,
        pan               = stem_chunk.pan,
        pitch_semitones   = stem_chunk.pitch_semitones,
        tempo_factor      = stem_chunk.tempo_factor,
        preserve_formants = stem_chunk.preserve_formants,
        eq_bands          = stem_chunk.eq_bands,
        reverb_mix        = stem_chunk.reverb_mix,
        delay_time_ms     = stem_chunk.delay_time_ms,
        delay_feedback    = stem_chunk.delay_feedback,
        fade_in_ms        = stem_chunk.fade_in_ms,
        fade_out_ms       = stem_chunk.fade_out_ms,
    )


def sum_stems(processed: List[np.ndarray]) -> np.ndarray:
    """
    Sum a list of (2, N) stem arrays into one master mix.
    All arrays must have the same N; shorter ones are zero-padded.
    """
    if not processed:
        return np.zeros((2, 0), dtype=np.float32)

    max_n = max(a.shape[1] for a in processed)
    out   = np.zeros((2, max_n), dtype=np.float32)
    for a in processed:
        n = a.shape[1]
        out[:, :n] += a

    # Soft-clip to prevent integer overflow downstream
    out = np.tanh(out / 1.2) * 1.2
    return out.astype(np.float32)


def apply_master_chain(
    audio:  np.ndarray,
    sr:     int,
    params: MasterParams,
) -> np.ndarray:
    """Apply master chain: gain → normalize → compress → limit → dither."""
    if audio.shape[1] == 0:
        return audio

    # Output gain
    if abs(params.output_gain_db) > 0.01:
        audio = audio * (10 ** (params.output_gain_db / 20.0))

    # Normalize
    if params.normalize:
        audio = apply_normalize(audio, target_db=-3.0)

    # Compress
    if params.compress:
        audio = apply_compressor(
            audio, sr,
            threshold  = params.compressor_threshold,
            ratio      = params.compressor_ratio,
        )

    # Limit
    audio = apply_limiter(audio, ceiling_db=params.limiter_ceiling_db)

    # Dither
    if params.dither:
        audio = apply_dither(audio, bit_depth=params.bit_depth)

    return audio.astype(np.float32)


# ─────────────────────────────────────────────────────────────────────────────

class OverlapAddMixer:
    """
    Stateful overlap-add mixer.  Call `add_chunk()` for each block of stems;
    retrieve completed chunks via `flush()`.

    The tail of the previous chunk (overlap region) is stored internally and
    cross-faded with the beginning of the current chunk.
    """

    def __init__(self, sr: int, overlap_ms: int = 50):
        self.sr           = sr
        self.overlap_n    = int(sr * overlap_ms / 1000.0)
        self._tail: Optional[np.ndarray] = None  # (2, overlap_n)

    def add_chunk(
        self,
        stem_chunks: List[StemChunk],
        master:      MasterParams,
    ) -> np.ndarray:
        """
        Process one set of stem chunks (same chunk_index) and return
        the cross-faded mixed chunk as (2, N) float32.
        """
        processed = [mix_stem_chunk(sc) for sc in stem_chunks]
        mix = sum_stems(processed)
        mix = apply_master_chain(mix, self.sr, master)

        if mix.shape[1] == 0:
            return mix

        # Cross-fade with previous tail
        if self._tail is not None and self.overlap_n > 0:
            ov = min(self.overlap_n, mix.shape[1], self._tail.shape[1])
            if ov > 0:
                fade_out, fade_in = _hann_crossfade(ov)
                mix[:, :ov] = (self._tail[:, :ov] * fade_out
                               + mix[:, :ov] * fade_in)

        # Store tail for next chunk
        if self.overlap_n > 0 and mix.shape[1] >= self.overlap_n:
            self._tail = mix[:, -self.overlap_n:].copy()
        else:
            self._tail = None

        return mix

    def reset(self):
        self._tail = None
