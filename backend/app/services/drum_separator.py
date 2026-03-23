"""
drum_separator.py
-----------------
Separates an isolated drum stem into kick / snare / hi-hat / cymbal / toms
using a three-stage pipeline:

  1. HPSS  – Harmonic-Percussive Source Separation splits the signal into a
             percussive component (transients: kick/snare/toms/hihat) and a
             harmonic component (sustained: cymbals/room).

  2. NMF   – Non-negative Matrix Factorisation decomposes the *percussive*
             magnitude spectrogram into spectral templates (W) and temporal
             activations (H).  Each NMF component naturally clusters around
             one drum-type because drums have highly repeatable spectral shapes.

  3. Wiener ratio masking – instead of hard binary gates, each drum type gets
             a soft ratio mask = (its NMF approximation) / (total signal + ε).
             This preserves phase coherence and avoids metallic artefacts.
"""
import os
import logging
import numpy as np
import librosa
import soundfile as sf
from scipy import signal as sp_signal

logger = logging.getLogger(__name__)


# ── Drum-type spectral / temporal profiles ────────────────────────────────────
# centroid_range (Hz): expected spectral centroid of the NMF template
# duration_range (ms): typical event hold-time (attack + decay)
DRUM_PROFILES = {
    "kick":   {"centroid": (30,   280),  "duration": (25,  250)},
    "snare":  {"centroid": (200, 3500),  "duration": (10,  120)},
    "hihat":  {"centroid": (5000, 18000),"duration": (4,    55)},
    "cymbal": {"centroid": (1800, 14000),"duration": (80, 3000)},
    "toms":   {"centroid": (80,   650),  "duration": (20,  250)},
}


def _gaussian_score(value: float, lo: float, hi: float) -> float:
    """Gaussian centred on [lo,hi] mid-point, σ = half-range."""
    mid  = (lo + hi) / 2.0
    half = (hi - lo) / 2.0 + 1e-6
    return float(np.exp(-0.5 * ((value - mid) / half) ** 2))


def _estimate_event_duration_ms(h_row: np.ndarray, hop: int, sr: int) -> float:
    """
    Estimate median event duration from an NMF activation row.
    Threshold H at 20 % of its peak; find contiguous runs above that level;
    return median run-length in milliseconds.
    """
    h_norm = h_row / (np.max(h_row) + 1e-10)
    above  = (h_norm > 0.20).astype(np.int8)
    diffs  = np.diff(np.concatenate([[0], above, [0]]))
    starts = np.where(diffs ==  1)[0]
    ends   = np.where(diffs == -1)[0]
    if len(starts) == 0:
        return 0.0
    lengths = ends - starts          # frames
    return float(np.median(lengths)) * hop / sr * 1000.0


def separate_drum_parts(drum_wav: str, output_dir: str) -> dict:
    """
    Parameters
    ----------
    drum_wav   : path to an isolated drum stem (wav/mp3/flac)
    output_dir : directory where kick.wav, snare.wav … will be written

    Returns
    -------
    dict  part_name → output_wav_path  (only for parts with audible content)
    """
    try:
        logger.info(f"[DRUMS] loading  {drum_wav}")
        audio, sr = librosa.load(drum_wav, sr=44100, mono=False)

        if audio.ndim == 1:
            audio = np.array([audio, audio])
        elif audio.ndim > 2:
            audio = audio[:2]
        mono = np.mean(audio, axis=0).astype(np.float32)

        # ── 1. STFT of the full signal (used for Wiener reconstruction) ──────
        n_fft, hop = 2048, 256          # short hop → good time resolution
        stft_full  = librosa.stft(mono, n_fft=n_fft, hop_length=hop)
        mag_full   = np.abs(stft_full).astype(np.float32)
        phase_full = np.angle(stft_full)
        freqs      = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
        n_freq, n_frames = mag_full.shape

        # ── 2. HPSS – separate transients from sustained content ─────────────
        # margin=(H_margin, P_margin): larger P_margin → more aggressive
        # percussive separation (keeps kick/snare sharp)
        logger.info("[DRUMS] running HPSS")
        stft_harm, stft_perc = librosa.decompose.hpss(
            stft_full, margin=(1.0, 5.0), power=2.0
        )
        mag_perc = np.abs(stft_perc).astype(np.float32)   # transients
        mag_harm = np.abs(stft_harm).astype(np.float32)   # cymbals / room

        # ── 3. NMF on the percussive magnitude ────────────────────────────────
        # n_components = 10 gives enough resolution to distinguish all drum types
        # without over-segmenting; 'nndsvda' init is deterministic & converges fast.
        n_comp = 10
        logger.info(f"[DRUMS] NMF  n_components={n_comp}")
        from sklearn.decomposition import NMF
        nmf = NMF(
            n_components=n_comp,
            init="nndsvda",
            max_iter=400,
            random_state=42,
            tol=1e-4,
        )
        # sklearn NMF expects (n_samples, n_features) = (n_frames, n_freq)
        H_T = nmf.fit_transform(mag_perc.T)   # (n_frames, n_comp)
        W_T = nmf.components_                  # (n_comp,   n_freq)
        W   = W_T.T                            # (n_freq,   n_comp)
        H   = H_T.T                            # (n_comp,   n_frames)

        # ── 4. Characterise each NMF component ───────────────────────────────
        # spectral centroid of each template
        comp_centroids = (freqs @ W) / (W.sum(axis=0) + 1e-10)   # (n_comp,)
        # median event duration from activation
        comp_durations = np.array(
            [_estimate_event_duration_ms(H[i], hop, sr) for i in range(n_comp)]
        )
        logger.info(f"[DRUMS] component centroids (Hz): "
                    f"{np.round(comp_centroids).astype(int).tolist()}")
        logger.info(f"[DRUMS] component durations (ms): "
                    f"{np.round(comp_durations).astype(int).tolist()}")

        # ── 5. Score each component for each drum type ────────────────────────
        # score = product of Gaussian scores for centroid and duration
        drum_names = list(DRUM_PROFILES.keys())
        assignment = np.zeros((n_comp, len(drum_names)), dtype=np.float32)
        for i in range(n_comp):
            for j, drum in enumerate(drum_names):
                p  = DRUM_PROFILES[drum]
                cs = _gaussian_score(comp_centroids[i], *p["centroid"])
                ds = _gaussian_score(comp_durations[i],  *p["duration"])
                assignment[i, j] = cs * ds

        # Normalise so scores across drum types sum to 1 per component
        # (a component can contribute fractionally to multiple types)
        row_sums = assignment.sum(axis=1, keepdims=True) + 1e-8
        assignment /= row_sums

        logger.info("[DRUMS] component assignment matrix (rows=comp, cols=drum):")
        for i in range(n_comp):
            row = "  ".join(f"{drum_names[j][:5]}={assignment[i,j]:.2f}"
                            for j in range(len(drum_names)))
            logger.info(f"  comp{i:02d}  centroid={comp_centroids[i]:.0f}Hz  "
                        f"dur={comp_durations[i]:.0f}ms  | {row}")

        # ── 6. Reconstruct each drum type via Wiener ratio masking ────────────
        os.makedirs(output_dir, exist_ok=True)
        parts: dict = {}

        # Pre-compute the Wiener denominator once (sum of all NMF approximations)
        # so each drum type's mask = its_approx / total_approx
        total_approx = W @ H                             # (n_freq, n_frames)
        # For cymbal we blend the harmonic component; add it to the denominator
        total_approx_with_harm = total_approx + mag_harm + 1e-8

        for j, drum in enumerate(drum_names):
            # Weighted reconstruction: give each component a weight = assignment[:,j]
            comp_weights = assignment[:, j]              # (n_comp,)

            if drum == "cymbal":
                # Cymbals = sustained high-freq content → use the harmonic
                # component from HPSS, gated to freq > 1.5 kHz
                base_mag = mag_harm.copy()
                hi_gate  = freqs < 1500
                base_mag[hi_gate, :] *= 0.1              # suppress low freqs
                wiener = base_mag / total_approx_with_harm
            else:
                # Percussive components: NMF reconstruction
                approx  = W @ (comp_weights[:, None] * H)   # (n_freq, n_frames)
                wiener  = approx / (total_approx + 1e-8)

            wiener = np.clip(wiener, 0.0, 1.0).astype(np.float32)

            out_stft  = (mag_full * wiener) * np.exp(1j * phase_full)
            out_audio = librosa.istft(out_stft, hop_length=hop)

            mx = float(np.max(np.abs(out_audio)))
            if mx < 0.005:
                logger.debug(f"[DRUMS] {drum} below threshold, skipping")
                continue

            gain = 0.80 if drum == "cymbal" else 0.85
            out_audio = out_audio / mx * gain
            stereo    = np.column_stack([out_audio, out_audio])
            path      = os.path.join(output_dir, f"{drum}.wav")
            sf.write(path, stereo, sr)
            parts[drum] = path
            logger.info(f"[DRUMS] saved {drum}  peak={mx:.3f}  → {path}")

        logger.info(f"[DRUMS] ✓ parts: {list(parts.keys())}")
        return parts

    except Exception as exc:
        logger.exception(f"[DRUMS] separation failed: {exc}")
        return {}
