"""
DSP processing using pedalboard (Spotify/JUCE) for pitch/tempo/effects
and scipy for parametric EQ. numpy for gain/pan.
"""
import logging
import math
import numpy as np
import soundfile as sf
from typing import List, Optional, Tuple
from scipy import signal as sp_signal

logger = logging.getLogger(__name__)

try:
    import pedalboard
    from pedalboard import Pedalboard, PitchShift, Reverb, Delay, Compressor, Gain
    from pedalboard import time_stretch
    HAS_PEDALBOARD = True
except ImportError:
    HAS_PEDALBOARD = False
    logger.warning("[DSP] pedalboard not available, pitch/tempo/effects disabled")


def db_to_linear(db: float) -> float:
    return math.pow(10.0, db / 20.0)


def apply_gain_pan(audio: np.ndarray, gain_db: float, pan: float, muted: bool) -> np.ndarray:
    """
    Apply gain and stereo pan.
    audio: float32 [channels, samples]
    pan: -1.0 (full left) to +1.0 (full right)
    """
    if muted:
        return np.zeros_like(audio)

    gain_linear = db_to_linear(gain_db)
    channels = audio.shape[0]

    if channels == 2:
        left_gain = gain_linear * math.sqrt(0.5 * (1.0 - pan))
        right_gain = gain_linear * math.sqrt(0.5 * (1.0 + pan))
        result = audio.copy()
        result[0] *= left_gain
        result[1] *= right_gain
        return result
    else:
        return audio * gain_linear


def _design_biquad(filter_type: str, freq_hz: float, gain_db: float,
                   q: float, sample_rate: int) -> np.ndarray:
    """
    Design a biquad filter. Returns sos (second-order sections) array.
    filter_type: 'low_shelf', 'peak', 'high_shelf'
    """
    A = math.pow(10.0, gain_db / 40.0)
    omega = 2.0 * math.pi * freq_hz / sample_rate
    sn = math.sin(omega)
    cs = math.cos(omega)
    alpha = sn / (2.0 * q) if q > 0 else sn / 2.0

    if filter_type == 'peak':
        b0 = 1.0 + alpha * A
        b1 = -2.0 * cs
        b2 = 1.0 - alpha * A
        a0 = 1.0 + alpha / A
        a1 = -2.0 * cs
        a2 = 1.0 - alpha / A
    elif filter_type == 'low_shelf':
        sqrtA = math.sqrt(A)
        b0 = A * ((A + 1) - (A - 1) * cs + 2 * sqrtA * alpha)
        b1 = 2 * A * ((A - 1) - (A + 1) * cs)
        b2 = A * ((A + 1) - (A - 1) * cs - 2 * sqrtA * alpha)
        a0 = (A + 1) + (A - 1) * cs + 2 * sqrtA * alpha
        a1 = -2 * ((A - 1) + (A + 1) * cs)
        a2 = (A + 1) + (A - 1) * cs - 2 * sqrtA * alpha
    else:  # high_shelf
        sqrtA = math.sqrt(A)
        b0 = A * ((A + 1) + (A - 1) * cs + 2 * sqrtA * alpha)
        b1 = -2 * A * ((A - 1) + (A + 1) * cs)
        b2 = A * ((A + 1) + (A - 1) * cs - 2 * sqrtA * alpha)
        a0 = (A + 1) - (A - 1) * cs + 2 * sqrtA * alpha
        a1 = 2 * ((A - 1) - (A + 1) * cs)
        a2 = (A + 1) - (A - 1) * cs - 2 * sqrtA * alpha

    b = np.array([b0 / a0, b1 / a0, b2 / a0])
    a = np.array([1.0, a1 / a0, a2 / a0])
    # Convert to SOS format
    sos = np.array([[b[0], b[1], b[2], 1.0, a[1], a[2]]])
    return sos


def apply_eq(audio: np.ndarray, sample_rate: int, eq_bands: list) -> np.ndarray:
    """
    Apply parametric EQ using scipy biquad filters.
    eq_bands: list of EQBandConfig objects
    """
    if not eq_bands:
        return audio
    result = audio.copy()
    channels = audio.shape[0]
    for band in eq_bands:
        if abs(band.gain_db) < 0.01:
            continue
        try:
            sos = _design_biquad(band.type, band.frequency_hz, band.gain_db,
                                  band.q_factor, sample_rate)
            for ch in range(channels):
                result[ch] = sp_signal.sosfilt(sos, result[ch])
        except Exception as e:
            logger.warning(f"[DSP] EQ band failed: {e}")
    return result


def apply_pitch_shift(audio: np.ndarray, sample_rate: int,
                      semitones: float, preserve_formants: bool) -> np.ndarray:
    """Pitch shift using pedalboard (JUCE RubberBand backend)."""
    if not HAS_PEDALBOARD or abs(semitones) < 0.01:
        return audio

    # pedalboard expects [samples, channels] or [samples]
    data = audio.T  # [samples, channels]
    try:
        board = Pedalboard([PitchShift(semitones=semitones)])
        processed = board(data, sample_rate)
        return processed.T  # back to [channels, samples]
    except Exception as e:
        logger.warning(f"[DSP] pitch shift failed: {e}")
        return audio


def apply_tempo_stretch(audio: np.ndarray, sample_rate: int,
                        tempo_factor: float) -> np.ndarray:
    """Time stretch without pitch change using pedalboard."""
    if not HAS_PEDALBOARD or abs(tempo_factor - 1.0) < 0.01:
        return audio

    data = audio.T  # [samples, channels]
    try:
        # time_stretch factor: <1.0 = slower, >1.0 = faster
        stretched = pedalboard.time_stretch(data, sample_rate, tempo_factor)
        return stretched.T
    except Exception as e:
        logger.warning(f"[DSP] tempo stretch failed: {e}")
        return audio


def apply_reverb(audio: np.ndarray, sample_rate: int, mix: float) -> np.ndarray:
    """Apply reverb using pedalboard."""
    if not HAS_PEDALBOARD or mix < 0.01:
        return audio
    data = audio.T
    try:
        board = Pedalboard([Reverb(room_size=0.5, wet_level=mix, dry_level=1.0 - mix)])
        processed = board(data, sample_rate)
        return processed.T
    except Exception as e:
        logger.warning(f"[DSP] reverb failed: {e}")
        return audio


def apply_delay(audio: np.ndarray, sample_rate: int,
                delay_ms: float, feedback: float) -> np.ndarray:
    """Apply delay using pedalboard."""
    if not HAS_PEDALBOARD or delay_ms < 1.0:
        return audio
    data = audio.T
    try:
        board = Pedalboard([Delay(delay_seconds=delay_ms / 1000.0, feedback=feedback)])
        processed = board(data, sample_rate)
        return processed.T
    except Exception as e:
        logger.warning(f"[DSP] delay failed: {e}")
        return audio


def process_stem(
    audio: np.ndarray,
    sample_rate: int,
    gain_db: float = 0.0,
    muted: bool = False,
    pan: float = 0.0,
    pitch_semitones: float = 0.0,
    tempo_factor: float = 1.0,
    preserve_formants: bool = True,
    eq_bands: list = None,
    reverb_mix: float = 0.0,
    delay_time_ms: float = 0.0,
    delay_feedback: float = 0.0,
) -> np.ndarray:
    """
    Full DSP chain: pitch -> tempo -> EQ -> gain/pan -> reverb -> delay
    audio: float32 [channels, samples]
    Returns: float32 [channels, samples]
    """
    if muted:
        return np.zeros_like(audio)

    result = audio.copy()

    # 1. Pitch shift (pedalboard)
    if abs(pitch_semitones) > 0.01:
        result = apply_pitch_shift(result, sample_rate, pitch_semitones, preserve_formants)

    # 2. Tempo stretch (pedalboard)
    if abs(tempo_factor - 1.0) > 0.01:
        result = apply_tempo_stretch(result, sample_rate, tempo_factor)

    # 3. EQ (scipy biquad)
    if eq_bands:
        result = apply_eq(result, sample_rate, eq_bands)

    # 4. Gain + pan (numpy)
    result = apply_gain_pan(result, gain_db, pan, muted=False)

    # 5. Reverb (pedalboard)
    if reverb_mix > 0.01:
        result = apply_reverb(result, sample_rate, reverb_mix)

    # 6. Delay (pedalboard)
    if delay_time_ms > 1.0:
        result = apply_delay(result, sample_rate, delay_time_ms, delay_feedback)

    return result.astype(np.float32)
