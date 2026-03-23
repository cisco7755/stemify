import numpy as np
import xxhash
import struct
import logging
from typing import List, Iterator, Tuple
from .models import ChunkSpec

logger = logging.getLogger(__name__)


def compute_chunk_specs(
    total_samples: int,
    sample_rate: int,
    first_chunk_duration: float = 1.0,
    chunk_duration: float = 10.0,
    overlap_percent: float = 0.1,
) -> List[ChunkSpec]:
    """
    Compute all chunk specs for an audio file.
    Returns list of ChunkSpec with sample-accurate boundaries and overlap.
    """
    specs = []
    overlap_samples = int(sample_rate * chunk_duration * overlap_percent)
    first_samples = int(sample_rate * first_chunk_duration)
    chunk_samples = int(sample_rate * chunk_duration)

    idx = 0
    pos = 0  # current read position (samples)

    while pos < total_samples:
        if idx == 0:
            # First chunk: shorter for low latency
            end = min(pos + first_samples + overlap_samples, total_samples)
            duration = (end - pos) / sample_rate
        else:
            end = min(pos + chunk_samples + overlap_samples, total_samples)
            duration = (end - pos) / sample_rate

        spec = ChunkSpec(
            index=idx,
            start_sample=pos,
            end_sample=end,
            start_time_sec=pos / sample_rate,
            duration_sec=duration,
            overlap_samples=overlap_samples if idx > 0 else 0,
        )
        specs.append(spec)

        if idx == 0:
            advance = first_samples
        else:
            advance = chunk_samples
        pos += advance
        idx += 1

    return specs


def apply_hann_window(chunk: np.ndarray, overlap_samples: int, at_start: bool = True) -> np.ndarray:
    """Apply 50% Hann window fade to overlap region."""
    if overlap_samples == 0 or chunk.shape[-1] < overlap_samples:
        return chunk

    chunk = chunk.copy()
    window = np.hanning(overlap_samples * 2)

    if at_start:
        # Fade in at start
        fade = window[:overlap_samples]
        chunk[..., :overlap_samples] *= fade
    else:
        # Fade out at end
        fade = window[overlap_samples:]
        chunk[..., -overlap_samples:] *= fade

    return chunk


def pcm_to_bytes(audio: np.ndarray) -> bytes:
    """Convert float32 numpy array to raw bytes (interleaved for stereo)."""
    if audio.ndim == 2:
        # [channels, samples] -> interleaved
        audio = audio.T  # [samples, channels]
    return audio.astype(np.float32).tobytes()


def bytes_to_pcm(data: bytes, channels: int) -> np.ndarray:
    """Convert raw bytes back to float32 numpy array."""
    arr = np.frombuffer(data, dtype=np.float32)
    if channels > 1:
        arr = arr.reshape(-1, channels).T  # [channels, samples]
    return arr


def compute_checksum(data: bytes) -> str:
    """Compute XXHash64 checksum of bytes."""
    return xxhash.xxh64(data).hexdigest()


def extract_chunk(
    audio: np.ndarray,
    spec: ChunkSpec,
) -> Tuple[np.ndarray, bytes, str]:
    """
    Extract a chunk from full audio array.
    Returns (chunk_array, raw_bytes, checksum).
    """
    chunk = audio[:, spec.start_sample:spec.end_sample]

    # Apply Hann window to overlap regions
    if spec.overlap_samples > 0:
        chunk = apply_hann_window(chunk, spec.overlap_samples, at_start=True)

    raw_bytes = pcm_to_bytes(chunk)
    checksum = compute_checksum(raw_bytes)

    return chunk, raw_bytes, checksum


def iter_chunks(
    audio: np.ndarray,
    sample_rate: int,
    first_chunk_duration: float = 1.0,
    chunk_duration: float = 10.0,
    overlap_percent: float = 0.1,
) -> Iterator[Tuple[ChunkSpec, bytes, str]]:
    """
    Iterate over all chunks of an audio array.
    Yields (spec, raw_bytes, checksum).
    """
    specs = compute_chunk_specs(
        audio.shape[1], sample_rate,
        first_chunk_duration, chunk_duration, overlap_percent
    )

    for spec in specs:
        _, raw_bytes, checksum = extract_chunk(audio, spec)
        yield spec, raw_bytes, checksum
