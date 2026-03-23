import av
import numpy as np
import logging
from typing import Generator, Tuple, Optional
from .config import get_config

logger = logging.getLogger(__name__)


def probe_audio(path: str) -> dict:
    """
    Probe file and return audio stream metadata.
    Returns dict with: duration, sample_rate, channels, codec, bit_rate
    """
    try:
        container = av.open(path)
        audio_stream = next((s for s in container.streams if s.type == 'audio'), None)
        if not audio_stream:
            container.close()
            raise ValueError("No audio stream found in file")

        info = {
            'duration': float(container.duration) / av.time_base if container.duration else 0.0,
            'sample_rate': audio_stream.codec_context.sample_rate,
            'channels': audio_stream.codec_context.channels,
            'codec': audio_stream.codec_context.name,
            'bit_rate': audio_stream.bit_rate or 0,
            'format': container.format.name,
        }
        container.close()
        return info
    except av.AVError as e:
        raise ValueError(f"Failed to probe file: {e}")


def decode_audio(
    path: str,
    target_sample_rate: int = 44100,
    start_ms: float = 0.0,
) -> Generator[Tuple[np.ndarray, int], None, None]:
    """
    Decode audio file to float32 PCM using PyAV.
    Yields (samples: np.ndarray shape [channels, N], sample_rate: int).
    Resamples to target_sample_rate if needed.
    """
    try:
        container = av.open(path)
        audio_stream = next((s for s in container.streams if s.type == 'audio'), None)
        if not audio_stream:
            container.close()
            raise ValueError("No audio stream found")

        # Set up resampler to float32 planar
        resampler = av.AudioResampler(
            format='fltp',           # float32 planar
            layout=audio_stream.codec_context.layout,
            rate=target_sample_rate,
        )

        # Seek if needed
        if start_ms > 0:
            seek_ts = int(start_ms * 1000 * av.time_base)
            container.seek(seek_ts)

        for packet in container.demux(audio=0):
            for frame in packet.decode():
                # Resample frame
                resampled = resampler.resample(frame)
                if resampled is None:
                    continue
                for out_frame in (resampled if hasattr(resampled, '__iter__') else [resampled]):
                    arr = out_frame.to_ndarray()  # shape: [channels, samples]
                    if arr.ndim == 1:
                        arr = arr[np.newaxis, :]
                    yield arr.astype(np.float32), target_sample_rate

        # Flush resampler
        flushed = resampler.resample(None)
        if flushed:
            for out_frame in (flushed if hasattr(flushed, '__iter__') else [flushed]):
                arr = out_frame.to_ndarray()
                if arr.ndim == 1:
                    arr = arr[np.newaxis, :]
                yield arr.astype(np.float32), target_sample_rate

        container.close()
    except av.AVError as e:
        raise ValueError(f"Decode failed: {e}")


def decode_full(path: str, target_sample_rate: int = 44100) -> Tuple[np.ndarray, int]:
    """
    Decode entire file into a single float32 array.
    Returns (audio: np.ndarray [channels, total_samples], sample_rate).
    """
    chunks = []
    sr = target_sample_rate
    for chunk, sr in decode_audio(path, target_sample_rate):
        chunks.append(chunk)

    if not chunks:
        raise ValueError("No audio decoded")

    # Ensure all chunks have same channel count
    max_ch = max(c.shape[0] for c in chunks)
    aligned = []
    for c in chunks:
        if c.shape[0] < max_ch:
            c = np.tile(c, (max_ch, 1))[:max_ch]
        aligned.append(c)

    return np.concatenate(aligned, axis=1), sr
