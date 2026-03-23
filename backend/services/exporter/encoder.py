"""
encoder.py
----------
Encode rendered audio to WAV, FLAC, MP3, or MP4 (video remux).

Two modes:
  1. `encode_chunk(audio, sr, path, fmt, bit_depth)` — write one chunk to disk
  2. `encode_final(chunk_paths, output_path, fmt, bit_depth, video_source)`
     — concatenate all chunks and write the final file (optionally remux video)

Uses PyAV for MP4 muxing/remux; soundfile for WAV/FLAC; lameenc for MP3.
"""
import logging
import os
import tempfile
from typing import List, Optional
import numpy as np

logger = logging.getLogger(__name__)

try:
    import soundfile as sf
    HAS_SF = True
except ImportError:
    HAS_SF = False
    logger.warning("[Encoder] soundfile not available — WAV/FLAC encoding disabled")

try:
    import av as pyav
    HAS_PYAV = True
except ImportError:
    HAS_PYAV = False
    logger.warning("[Encoder] PyAV not available — MP4 muxing disabled")

try:
    import lameenc
    HAS_LAME = True
except ImportError:
    HAS_LAME = False


# ─────────────────────────────────────────────────────────────────────────────
# Bit-depth helpers
# ─────────────────────────────────────────────────────────────────────────────

def _sf_subtype(bit_depth: int, fmt: str) -> str:
    if fmt == "flac":
        return "PCM_24" if bit_depth >= 24 else "PCM_16"
    if bit_depth == 32:
        return "FLOAT"
    if bit_depth >= 24:
        return "PCM_24"
    return "PCM_16"


def _to_interleaved(audio: np.ndarray) -> np.ndarray:
    """Convert (2, N) to (N, 2) interleaved float32."""
    return audio.T.astype(np.float32)


# ─────────────────────────────────────────────────────────────────────────────
# Chunk encoder
# ─────────────────────────────────────────────────────────────────────────────

def encode_chunk(
    audio:     np.ndarray,  # (2, N) float32
    sr:        int,
    path:      str,
    fmt:       str = "wav",
    bit_depth: int = 24,
) -> str:
    """Encode one audio chunk to `path`. Returns the path written."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    fmt = fmt.lower()
    if fmt in ("wav", "flac"):
        if not HAS_SF:
            raise RuntimeError("soundfile required for wav/flac encoding")
        interleaved = _to_interleaved(audio)
        sf.write(path, interleaved, sr, subtype=_sf_subtype(bit_depth, fmt))
        return path

    if fmt == "mp3":
        return _encode_mp3_chunk(audio, sr, path)

    if fmt == "mp4":
        return _encode_mp4_chunk(audio, sr, path)

    # Fallback to wav
    logger.warning("[Encoder] unknown format '%s', falling back to wav", fmt)
    return encode_chunk(audio, sr, path, "wav", bit_depth)


def _encode_mp3_chunk(audio: np.ndarray, sr: int, path: str) -> str:
    if HAS_LAME:
        encoder = lameenc.Encoder()
        encoder.set_bit_rate(320)
        encoder.set_in_sample_rate(sr)
        encoder.set_channels(2)
        encoder.set_quality(2)
        left  = (audio[0] * 32767).astype(np.int16)
        right = (audio[1] * 32767).astype(np.int16)
        interleaved = np.empty(len(left) + len(right), dtype=np.int16)
        interleaved[0::2] = left
        interleaved[1::2] = right
        mp3_data = encoder.encode(interleaved.tobytes()) + encoder.flush()
        with open(path, "wb") as f:
            f.write(mp3_data)
        return path

    # Fallback: write wav and let caller deal with it
    logger.warning("[Encoder] lameenc not available, writing wav instead of mp3")
    wav_path = path.replace(".mp3", ".wav")
    return encode_chunk(audio, sr, wav_path, "wav")


def _encode_mp4_chunk(audio: np.ndarray, sr: int, path: str) -> str:
    """Write audio-only MP4 chunk (AAC) via PyAV."""
    if not HAS_PYAV:
        logger.warning("[Encoder] PyAV not available, writing wav for mp4 chunk")
        return encode_chunk(audio, sr, path.replace(".mp4", ".wav"), "wav")

    output = pyav.open(path, mode="w", format="mp4")
    astream = output.add_stream("aac", rate=sr)
    astream.layout = "stereo"

    interleaved = _to_interleaved(audio)  # (N, 2)
    frame = pyav.AudioFrame.from_ndarray(
        audio.astype(np.float32),   # (2, N)
        format="fltp",
        layout="stereo",
    )
    frame.sample_rate = sr
    frame.pts = 0

    for packet in astream.encode(frame):
        output.mux(packet)
    for packet in astream.encode(None):
        output.mux(packet)

    output.close()
    return path


# ─────────────────────────────────────────────────────────────────────────────
# Final file assembly
# ─────────────────────────────────────────────────────────────────────────────

def concatenate_chunks(chunk_paths: List[str], sr: int) -> np.ndarray:
    """Load all chunk WAV files and concatenate into one (2, N) array."""
    parts = []
    for p in chunk_paths:
        if not os.path.exists(p):
            logger.warning("[Encoder] chunk not found, skipping: %s", p)
            continue
        import soundfile as _sf
        data, _ = _sf.read(p, dtype="float32")
        if data.ndim == 1:
            data = np.stack([data, data])
        else:
            data = data.T  # (N, 2) → (2, N)
        parts.append(data)
    if not parts:
        return np.zeros((2, 0), dtype=np.float32)
    return np.concatenate(parts, axis=1).astype(np.float32)


def encode_final(
    chunk_paths:   List[str],
    output_path:   str,
    sr:            int,
    fmt:           str = "wav",
    bit_depth:     int = 24,
    video_source:  Optional[str] = None,
) -> str:
    """
    Concatenate all chunk files and write the final output.

    If `video_source` is provided and `fmt == "mp4"`, remux the video stream
    from the source file alongside the mixed audio track.
    """
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    audio = concatenate_chunks(chunk_paths, sr)

    if fmt == "mp4" and video_source:
        return _remux_video(audio, sr, video_source, output_path, bit_depth)

    return encode_chunk(audio, sr, output_path, fmt, bit_depth)


def _remux_video(
    audio:        np.ndarray,
    sr:           int,
    video_source: str,
    output_path:  str,
    bit_depth:    int = 24,
) -> str:
    """
    Remux video stream from `video_source` with new mixed audio into `output_path`.
    Video stream is copied (no re-encode); audio is encoded as AAC stereo.
    """
    if not HAS_PYAV:
        logger.error("[Encoder] PyAV required for video remux")
        # Fallback: write audio only
        return encode_chunk(audio, sr, output_path.replace(".mp4", ".wav"))

    src    = pyav.open(video_source)
    output = pyav.open(output_path, mode="w", format="mp4")

    # Copy all video streams
    v_map = {}
    for s in src.streams:
        if s.type == "video":
            out_stream = output.add_stream(template=s)
            v_map[s.index] = out_stream

    # Add new audio stream
    astream = output.add_stream("aac", rate=sr)
    astream.layout = "stereo"

    # Encode the mixed audio first
    frame = pyav.AudioFrame.from_ndarray(
        audio.astype(np.float32), format="fltp", layout="stereo"
    )
    frame.sample_rate = sr
    frame.pts = 0
    for packet in astream.encode(frame):
        output.mux(packet)
    for packet in astream.encode(None):
        output.mux(packet)

    # Demux video packets from source and copy
    for packet in src.demux():
        if packet.stream.type == "video" and packet.stream.index in v_map:
            packet.stream = v_map[packet.stream.index]
            output.mux(packet)

    src.close()
    output.close()
    logger.info("[Encoder] video remux complete → %s", output_path)
    return output_path
