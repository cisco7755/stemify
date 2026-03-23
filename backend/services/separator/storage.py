import os
import logging
import subprocess
import soundfile as sf
import numpy as np
import xxhash
from typing import Tuple

logger = logging.getLogger(__name__)


def write_stem_chunk(
    output_dir: str,
    job_id: str,
    stem_id: str,
    chunk_index: int,
    audio: np.ndarray,
    sample_rate: int,
) -> Tuple[str, str]:
    """Write stem chunk as OGG Vorbis (falls back to WAV if ffmpeg unavailable)."""
    job_dir = os.path.join(output_dir, job_id, stem_id)
    os.makedirs(job_dir, exist_ok=True)

    wav_path = os.path.join(job_dir, f"chunk_{chunk_index:05d}.wav")
    ogg_path = os.path.join(job_dir, f"chunk_{chunk_index:05d}.ogg")

    data = audio.T if audio.ndim == 2 else audio
    sf.write(wav_path, data, sample_rate, subtype='FLOAT')

    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-i", wav_path,
             "-c:a", "libvorbis", "-q:a", "6", "-ac", "2", ogg_path],
            capture_output=True, timeout=60,
        )
        if r.returncode == 0 and os.path.exists(ogg_path):
            os.remove(wav_path)
            path = ogg_path
        else:
            path = wav_path
    except Exception as e:
        logger.warning("[Storage] OGG conversion failed (%s), using WAV", e)
        path = wav_path

    with open(path, 'rb') as f:
        checksum = xxhash.xxh64(f.read()).hexdigest()
    return path, checksum


def storage_ref(output_dir: str, job_id: str, stem_id: str, chunk_index: int) -> str:
    ogg = os.path.join(output_dir, job_id, stem_id, f"chunk_{chunk_index:05d}.ogg")
    wav = os.path.join(output_dir, job_id, stem_id, f"chunk_{chunk_index:05d}.wav")
    if os.path.exists(ogg):
        return f"local://{ogg}"
    return f"local://{wav}"


def cleanup_job(output_dir: str, job_id: str) -> None:
    import shutil
    job_dir = os.path.join(output_dir, job_id)
    if os.path.exists(job_dir):
        shutil.rmtree(job_dir, ignore_errors=True)
