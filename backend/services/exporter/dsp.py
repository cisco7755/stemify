"""
dsp.py
------
Per-stem DSP transforms for the Exporter/Render service.

Chain (in order):
  1. Pitch shift          (pedalboard PitchShift — GIL-releasing)
  2. Tempo stretch        (pedalboard time_stretch — GIL-releasing)
  3. EQ                   (scipy biquad filters)
  4. Gain + Pan           (numpy)
  5. Fade in / out        (numpy linear ramp)
  6. Reverb               (pedalboard Reverb)
  7. Delay                (pedalboard Delay)

All processing is float32 stereo (2, N).
"""
import logging
import numpy as np
from typing import List, Optional

logger = logging.getLogger(__name__)

# ── Optional pedalboard import ────────────────────────────────────────────────
try:
    from pedalboard import Pedalboard, PitchShift, Reverb, Delay
    from pedalboard import time_stretch as pb_time_stretch
    HAS_PEDALBOARD = True
    logger.info("[DSP] pedalboard available")
except ImportError:
    HAS_PEDALBOARD = False
    logger.warning("[DSP] pedalboard not available — pitch/tempo/reverb/delay disabled")

# ── Optional scipy import ─────────────────────────────────────────────────────
try:
    from scipy import signal as sp_signal
    HAS_SCIPY = True
except ImportError:
    HAS_SCIPY = False
    logger.warning("[DSP] scipy not available — EQ disabled")


# ─────────────────────────────────────────────────────────────────────────────
# EQ helpers
# ─────────────────────────────────────────────────────────────────────────────

def _biquad_sos(freq_hz: float, gain_db: float, q: float,
                filter_type: str, sr: int) -> Optional[np.ndarray]:
    """Return second-order sections for one EQ band, or None on error."""
    if not HAS_SCIPY:
        return None
    try:
        if filter_type == "low_shelf":
            sos = sp_signal.butter(2, freq_hz, btype='low', fs=sr, output='sos')
            # Apply gain by scaling the b coefficients (approximate low shelf)
            # For a proper shelf use bilinear transform — simplified version:
            sos = sp_signal.iirpeak(freq_hz / (sr / 2), q, fs=sr)
        elif filter_type == "high_shelf":
            sos = sp_signal.butter(2, freq_hz, btype='high', fs=sr, output='sos')
        elif filter_type == "peak":
            # iirpeak: freq in normalised form 0..1
            w0  = freq_hz / (sr / 2)
            w0  = max(1e-4, min(w0, 1.0 - 1e-4))
            sos = sp_signal.iirpeak(w0, q)
        else:
            return None
        return sos
    except Exception as e:
        logger.debug("[DSP] biquad_sos failed: %s", e)
        return None


def apply_eq(audio: np.ndarray, sr: int, eq_bands: list) -> np.ndarray:
    """
    Apply a list of EQ bands.

    Parameters
    ----------
    audio    : (2, N) float32
    sr       : sample rate
    eq_bands : list of dicts with keys: frequency_hz, gain_db, q, type

    Returns
    -------
    (2, N) float32
    """
    if not HAS_SCIPY or not eq_bands:
        return audio

    out = audio.astype(np.float64)
    for band in eq_bands:
        freq  = float(band.get("frequency_hz", 1000))
        gain  = float(band.get("gain_db", 0))
        q     = float(band.get("q", 1.0))
        btype = str(band.get("type", "peak"))

        if abs(gain) < 0.1:
            continue

        sos = _biquad_sos(freq, gain, q, btype, sr)
        if sos is None:
            continue

        gain_lin = 10 ** (gain / 20.0)
        for ch in range(out.shape[0]):
            filtered = sp_signal.sosfilt(sos, out[ch])
            # Blend filtered and dry by gain amount (soft peak approach)
            out[ch] = out[ch] + (filtered - out[ch]) * abs(gain_lin - 1.0)

    return out.astype(np.float32)


# ─────────────────────────────────────────────────────────────────────────────
# Fade helpers
# ─────────────────────────────────────────────────────────────────────────────

def apply_fades(audio: np.ndarray, sr: int,
                fade_in_ms: float, fade_out_ms: float) -> np.ndarray:
    """Apply linear fade-in and/or fade-out to (2, N) audio."""
    n = audio.shape[1]
    out = audio.copy()

    if fade_in_ms > 0:
        fade_in_samples = min(int(sr * fade_in_ms / 1000.0), n)
        ramp = np.linspace(0.0, 1.0, fade_in_samples, dtype=np.float32)
        out[:, :fade_in_samples] *= ramp

    if fade_out_ms > 0:
        fade_out_samples = min(int(sr * fade_out_ms / 1000.0), n)
        ramp = np.linspace(1.0, 0.0, fade_out_samples, dtype=np.float32)
        out[:, n - fade_out_samples:] *= ramp

    return out


# ─────────────────────────────────────────────────────────────────────────────
# Master chain helpers
# ─────────────────────────────────────────────────────────────────────────────

def apply_limiter(audio: np.ndarray, ceiling_db: float = -1.0) -> np.ndarray:
    """Hard limiter with soft knee via np.tanh shaping."""
    ceiling = 10 ** (ceiling_db / 20.0)
    peak    = float(np.max(np.abs(audio)))
    if peak < 1e-6:
        return audio
    if peak > ceiling:
        audio = audio / peak * ceiling * np.tanh(audio / (ceiling + 1e-8))
    return np.clip(audio, -ceiling, ceiling)


def apply_compressor(audio: np.ndarray, sr: int,
                     threshold: float = -18.0,
                     ratio: float     = 4.0,
                     attack_ms: float = 5.0,
                     release_ms: float = 50.0) -> np.ndarray:
    """
    Simple RMS compressor (mono sidechain on stereo signal).
    Fast implementation using exponential envelopes.
    """
    threshold_lin = 10 ** (threshold / 20.0)
    attack_coef   = np.exp(-1.0 / (sr * attack_ms  / 1000.0))
    release_coef  = np.exp(-1.0 / (sr * release_ms / 1000.0))

    mono   = np.mean(audio, axis=0)
    rms_env = np.zeros(mono.shape[0], dtype=np.float32)
    env     = 0.0
    for i, s in enumerate(np.abs(mono)):
        if s > env:
            env = attack_coef * env + (1.0 - attack_coef) * s
        else:
            env = release_coef * env + (1.0 - release_coef) * s
        rms_env[i] = env

    gain_reduction = np.ones_like(rms_env)
    mask = rms_env > threshold_lin
    gain_reduction[mask] = (threshold_lin
                            + (rms_env[mask] - threshold_lin) / ratio) \
                           / (rms_env[mask] + 1e-10)

    return (audio * gain_reduction).astype(np.float32)


def apply_normalize(audio: np.ndarray, target_db: float = -1.0) -> np.ndarray:
    """Peak normalise to target_db."""
    peak = float(np.max(np.abs(audio)))
    if peak < 1e-6:
        return audio
    target_lin = 10 ** (target_db / 20.0)
    return (audio * (target_lin / peak)).astype(np.float32)


def apply_dither(audio: np.ndarray, bit_depth: int = 16) -> np.ndarray:
    """TPDF dither before integer quantisation."""
    if bit_depth <= 0 or bit_depth >= 32:
        return audio
    lsb = 2.0 / (2 ** bit_depth)
    noise = (np.random.triangular(-1, 0, 1, audio.shape) * lsb * 0.5).astype(np.float32)
    return audio + noise


# ─────────────────────────────────────────────────────────────────────────────
# Main per-stem transform
# ─────────────────────────────────────────────────────────────────────────────

def process_stem(
    audio:             np.ndarray,   # (2, N) float32
    sr:                int,
    *,
    gain_db:           float = 0.0,
    muted:             bool  = False,
    pan:               float = 0.0,  # -1.0 … +1.0
    pitch_semitones:   float = 0.0,
    tempo_factor:      float = 1.0,
    preserve_formants: bool  = False,
    eq_bands:          list  = (),
    reverb_mix:        float = 0.0,
    delay_time_ms:     float = 0.0,
    delay_feedback:    float = 0.0,
    fade_in_ms:        float = 0.0,
    fade_out_ms:       float = 0.0,
) -> np.ndarray:
    """
    Apply full DSP chain to a stem.

    Returns
    -------
    (2, N) float32  — N may change if tempo_factor != 1.0
    """
    if muted or audio.shape[1] == 0:
        return np.zeros_like(audio)

    # Ensure float32 stereo
    audio = audio.astype(np.float32)
    if audio.ndim == 1:
        audio = np.stack([audio, audio])

    # 1. Pitch shift
    if HAS_PEDALBOARD and abs(pitch_semitones) > 0.01:
        try:
            board = Pedalboard([PitchShift(semitones=pitch_semitones)])
            audio = board(audio, sr)
        except Exception as e:
            logger.warning("[DSP] PitchShift failed: %s", e)

    # 2. Tempo stretch
    if HAS_PEDALBOARD and abs(tempo_factor - 1.0) > 0.001:
        try:
            audio = pb_time_stretch(audio, sr, stretch_factor=tempo_factor,
                                    preserve_formants=preserve_formants)
        except Exception as e:
            logger.warning("[DSP] time_stretch failed: %s", e)

    # 3. EQ
    if eq_bands:
        audio = apply_eq(audio, sr, eq_bands)

    # 4. Gain
    if abs(gain_db) > 0.01:
        audio = audio * (10 ** (gain_db / 20.0))

    # 5. Pan (constant-power)
    if abs(pan) > 0.001:
        angle = (pan + 1.0) / 2.0 * (np.pi / 2.0)
        audio[0] = audio[0] * np.cos(angle)
        audio[1] = audio[1] * np.sin(angle)

    # 6. Fades
    if fade_in_ms > 0 or fade_out_ms > 0:
        audio = apply_fades(audio, sr, fade_in_ms, fade_out_ms)

    # 7. Reverb
    if HAS_PEDALBOARD and reverb_mix > 0.001:
        try:
            board = Pedalboard([Reverb(room_size=0.5, wet_level=reverb_mix,
                                       dry_level=1.0 - reverb_mix)])
            audio = board(audio, sr)
        except Exception as e:
            logger.warning("[DSP] Reverb failed: %s", e)

    # 8. Delay
    if HAS_PEDALBOARD and delay_time_ms > 0.0:
        try:
            board = Pedalboard([Delay(delay_seconds=delay_time_ms / 1000.0,
                                      feedback=delay_feedback, mix=0.5)])
            audio = board(audio, sr)
        except Exception as e:
            logger.warning("[DSP] Delay failed: %s", e)

    return audio.astype(np.float32)
