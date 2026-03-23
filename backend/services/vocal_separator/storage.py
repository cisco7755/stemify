import os
import logging
import soundfile as sf
import numpy as np
import xxhash
from typing import Tuple

logger = logging.getLogger(__name__)


def write_vocal_chunk(
    output_dir: str,
    job_id: str,
    vocal_part: str,
    chunk_index: int,
    audio: np.ndarray,
    sample_rate: int,
) -> Tuple[str, str]:
    """Write vocal part chunk to WAV. Returns (path, checksum)."""
    out_dir = os.path.join(output_dir, job_id, vocal_part)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"chunk_{chunk_index:05d}.wav")
    data = audio.T if audio.ndim == 2 else audio
    sf.write(path, data, sample_rate, subtype='FLOAT')
    with open(path, 'rb') as f:
        checksum = xxhash.xxh64(f.read()).hexdigest()
    return path, checksum


def storage_ref(output_dir: str, job_id: str, vocal_part: str, chunk_index: int) -> str:
    return f"local://{output_dir}/{job_id}/{vocal_part}/chunk_{chunk_index:05d}.wav"
