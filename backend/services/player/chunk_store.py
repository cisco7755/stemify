"""
Loads and serves audio chunks from local storage refs.
Provides HTTP range support for partial chunk downloads.
"""
import os
import logging
import asyncio
import numpy as np
import soundfile as sf
import aiofiles
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


def load_chunk(storage_ref: str) -> Optional[Tuple[np.ndarray, int]]:
    """
    Synchronously load a chunk from local storage.
    storage_ref format: local:///path/to/file.wav
    Returns (audio [channels, samples], sample_rate) or None.
    """
    path = storage_ref.replace("local://", "")
    if not os.path.exists(path):
        logger.warning(f"[ChunkStore] file not found: {path}")
        return None
    try:
        audio, sr = sf.read(path, dtype='float32')
        if audio.ndim == 1:
            audio = audio[np.newaxis, :]
        else:
            audio = audio.T  # [channels, samples]
        return audio, sr
    except Exception as e:
        logger.error(f"[ChunkStore] load error {path}: {e}")
        return None


async def load_chunk_async(storage_ref: str) -> Optional[Tuple[np.ndarray, int]]:
    """Async wrapper for load_chunk."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, load_chunk, storage_ref)


def mix_stems(
    stems: dict,  # stem_id -> (audio [channels, samples], sample_rate)
    stem_volumes: dict,  # stem_id -> float (0.0 - 1.0)
    master_volume: float,
    muted_stems: set,
) -> Tuple[Optional[np.ndarray], int]:
    """
    Mix multiple stems into a single stereo output.
    Returns (mixed [2, samples], sample_rate).
    """
    if not stems:
        return None, 44100

    # Find reference SR and length
    ref_sr = next(iter(stems.values()))[1]
    max_len = max(a.shape[-1] for a, _ in stems.values())
    channels = 2

    mix = np.zeros((channels, max_len), dtype=np.float32)

    for stem_id, (audio, sr) in stems.items():
        if stem_id in muted_stems:
            continue
        vol = stem_volumes.get(stem_id, 1.0) * master_volume
        if vol == 0.0:
            continue

        # Pad/trim to match mix length
        n = audio.shape[-1]
        if n < max_len:
            padded = np.zeros((audio.shape[0], max_len), dtype=np.float32)
            padded[:, :n] = audio
            audio = padded
        elif n > max_len:
            audio = audio[:, :max_len]

        # Mono to stereo
        if audio.shape[0] == 1:
            audio = np.tile(audio, (2, 1))
        elif audio.shape[0] > 2:
            audio = audio[:2]

        mix += audio * vol

    # Soft clip to prevent clipping
    mix = np.tanh(mix)
    return mix, ref_sr


async def read_file_range(path: str, start: int, end: int) -> bytes:
    """Read a byte range from a file (for HTTP Range requests)."""
    async with aiofiles.open(path, 'rb') as f:
        await f.seek(start)
        length = end - start + 1
        return await f.read(length)
