"""
storage.py
----------
Load audio chunks from storage references.

Supported ref formats:
  local://<absolute_path>   — local file on disk
  <absolute_path>           — treated as local (no prefix)
  http(s)://...             — download via requests (with TTL refresh)
"""
import logging
import os
import tempfile
from typing import Optional, Tuple
import numpy as np

logger = logging.getLogger(__name__)

try:
    import av as pyav
    HAS_PYAV = True
except ImportError:
    HAS_PYAV = False
    logger.warning("[Storage] PyAV not available, falling back to librosa")

try:
    import librosa
    HAS_LIBROSA = True
except ImportError:
    HAS_LIBROSA = False


def resolve_ref(storage_ref: str) -> Optional[str]:
    """Resolve a storage ref to a local absolute path (or None if remote)."""
    if storage_ref.startswith("local://"):
        return storage_ref[len("local://"):]
    if storage_ref.startswith("/") or os.path.isabs(storage_ref):
        return storage_ref
    return None  # Remote URL — caller must handle


def load_audio(storage_ref: str, target_sr: int = 44100) -> Tuple[np.ndarray, int]:
    """
    Load audio from a storage ref.

    Returns
    -------
    audio : (2, N) float32
    sr    : actual sample rate
    """
    path = resolve_ref(storage_ref)
    if path is None:
        return _load_remote(storage_ref, target_sr)

    if not os.path.exists(path):
        logger.error("[Storage] file not found: %s", path)
        raise FileNotFoundError(f"Storage ref not found: {storage_ref}")

    if HAS_PYAV:
        return _load_pyav(path, target_sr)
    elif HAS_LIBROSA:
        return _load_librosa(path, target_sr)
    else:
        raise RuntimeError("No audio loading backend available (need pyav or librosa)")


def _load_pyav(path: str, target_sr: int) -> Tuple[np.ndarray, int]:
    """Load audio via PyAV (preferred — proper C libav bindings, no GIL hold)."""
    import av as _av
    import fractions

    container = _av.open(path)
    stream    = next(s for s in container.streams if s.type == 'audio')
    sr        = stream.rate

    resampler = _av.audio.resampler.AudioResampler(
        format='fltp',        # float32 planar
        layout='stereo',
        rate=target_sr,
    )

    frames = []
    for packet in container.demux(stream):
        for frame in packet.decode():
            resampled = resampler.resample(frame)
            if resampled:
                arr = resampled.to_ndarray()  # (channels, samples)
                frames.append(arr)

    # Flush resampler
    for frame in resampler.resample(None):
        arr = frame.to_ndarray()
        frames.append(arr)

    container.close()

    if not frames:
        return np.zeros((2, 0), dtype=np.float32), target_sr

    audio = np.concatenate(frames, axis=1).astype(np.float32)
    if audio.shape[0] == 1:
        audio = np.vstack([audio, audio])
    elif audio.shape[0] > 2:
        audio = audio[:2]

    return audio, target_sr


def _load_librosa(path: str, target_sr: int) -> Tuple[np.ndarray, int]:
    """Fallback loader using librosa."""
    audio_mono, sr = librosa.load(path, sr=target_sr, mono=False)
    if audio_mono.ndim == 1:
        audio = np.vstack([audio_mono, audio_mono])
    else:
        audio = audio_mono[:2] if audio_mono.shape[0] > 2 else audio_mono
    return audio.astype(np.float32), sr


def _load_remote(url: str, target_sr: int) -> Tuple[np.ndarray, int]:
    """Download a remote URL to a temp file, then load."""
    try:
        import requests
    except ImportError:
        raise RuntimeError("requests library required for remote storage refs")

    logger.info("[Storage] downloading remote ref: %s", url[:80])
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()

    suffix = ".wav"
    for ext in [".flac", ".mp3", ".ogg", ".mp4"]:
        if ext in url:
            suffix = ext
            break

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(resp.content)
        tmp_path = f.name

    try:
        return load_audio(f"local://{tmp_path}", target_sr)
    finally:
        os.unlink(tmp_path)
