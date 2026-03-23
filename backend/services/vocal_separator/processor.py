import os
import sys
import logging
import tempfile
import numpy as np
import soundfile as sf
from typing import Dict, Tuple, List, Optional

logger = logging.getLogger(__name__)

# Add backend app to path so the existing VocalSeparator can be imported
_BACKEND_APP = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'app'))
if _BACKEND_APP not in sys.path:
    sys.path.insert(0, _BACKEND_APP)


class VocalProcessor:
    """
    Wraps the existing VocalSeparator to process individual vocal stem chunks.
    Splits a vocals stem into multiple parts: lead, backing, soprano, alto, tenor, bass.

    The heavy lifting (pyin pitch estimation, Wiener masking, spectral separation)
    is entirely delegated to the existing VocalSeparator — no logic is duplicated here.
    """

    def __init__(self):
        self._separator = None

    def _get_separator(self):
        """Lazily initialise the existing VocalSeparator (avoids import-time librosa load)."""
        if self._separator is None:
            from services.vocal_separator import VocalSeparator  # from app/services/vocal_separator.py
            self._separator = VocalSeparator()
        return self._separator

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _pcm_bytes_to_wav(self, audio_data: bytes, sample_rate: int, channels: int) -> str:
        """Convert raw PCM float32 bytes to a temporary WAV file. Returns the path."""
        arr = np.frombuffer(audio_data, dtype=np.float32)
        if channels > 1:
            arr = arr.reshape(-1, channels)
        else:
            arr = arr.reshape(-1, 1)
        tmp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
        sf.write(tmp.name, arr, sample_rate, subtype='FLOAT')
        return tmp.name

    def _load_audio(self, path: str) -> Tuple[np.ndarray, int]:
        """Load a WAV file as [channels, samples] float32 array."""
        audio, sr = sf.read(path, dtype='float32')
        if audio.ndim == 1:
            audio = audio[np.newaxis, :]
        else:
            audio = audio.T  # soundfile gives [samples, channels] -> transpose to [channels, samples]
        return audio, sr

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def separate(
        self,
        job_id: str,
        chunk_index: int,
        audio_data: bytes,
        sample_rate: int,
        channels: int,
        expected_parts: List[str],
        mode: str = "LL",
    ) -> Dict[str, Tuple[np.ndarray, int]]:
        """
        Split a vocal chunk into individual vocal parts.

        Delegates to VocalSeparator.separate_voice_types() which uses pyin-based
        pitch estimation to route frames to soprano / alto / tenor / bass tracks,
        then synthesises 'lead' and 'backing' convenience stems.

        Returns:
            Dict mapping part_name -> (audio [channels, samples], sample_rate)
        """
        results: Dict[str, Tuple[np.ndarray, int]] = {}
        chunk_dir = tempfile.mkdtemp(prefix=f"vocalsep_{job_id}_{chunk_index}_")
        wav_path = self._pcm_bytes_to_wav(audio_data, sample_rate, channels)

        try:
            separator = self._get_separator()

            # separate_voice_types returns Tuple[bool, Dict[str, str]]
            success, voice_parts = separator.separate_voice_types(wav_path, chunk_dir)

            if success and voice_parts:
                for part_name, part_path in voice_parts.items():
                    # Normalise part names:
                    #   "lead_vocal"   -> "lead"
                    #   "backing_vocal" -> "backing"
                    #   "vocal_whisper" -> "whisper"
                    #   "soprano" / "alto" / "tenor" / "bass" pass through unchanged
                    normalized = (
                        part_name.lower()
                        .replace("_vocal", "")
                        .replace("vocal_", "")
                        .replace("voice_", "")
                    )

                    if os.path.exists(part_path):
                        try:
                            audio, sr = self._load_audio(part_path)
                            results[normalized] = (audio, sr)
                        except Exception as e:
                            logger.warning(f"[VocalProcessor] could not load part '{part_name}' from {part_path}: {e}")

                # Synthesise "lead" as the highest-energy part if not already present
                if "lead" not in results and results:
                    best_part = max(
                        results.items(),
                        key=lambda kv: float(np.mean(np.abs(kv[1][0])))
                    )
                    results["lead"] = best_part[1]

                # Synthesise "backing" as a reduced-gain mix of non-lead parts if absent
                if "backing" not in results and len(results) > 1:
                    non_lead = [(k, v) for k, v in results.items() if k != "lead"]
                    if non_lead:
                        ref_audio, ref_sr = non_lead[0][1]
                        mix = np.zeros_like(ref_audio)
                        for _, (audio, _) in non_lead:
                            min_len = min(mix.shape[-1], audio.shape[-1])
                            mix_ch = min(mix.shape[0], audio.shape[0])
                            mix[:mix_ch, :min_len] += audio[:mix_ch, :min_len] * 0.6
                        results["backing"] = (mix, ref_sr)

            else:
                # Fallback: return original audio as "lead" if separator produced nothing
                logger.warning(
                    f"[VocalProcessor] separator returned no parts for chunk {chunk_index}, "
                    "using original audio as 'lead'"
                )
                audio, sr = self._load_audio(wav_path)
                results["lead"] = (audio, sr)

        except Exception as e:
            logger.error(f"[VocalProcessor] separation failed at chunk {chunk_index}: {e}")
            # On any unexpected error return the original audio labelled as lead
            try:
                audio, sr = self._load_audio(wav_path)
                results["lead"] = (audio, sr)
            except Exception:
                pass

        finally:
            try:
                os.unlink(wav_path)
            except Exception:
                pass
            import shutil
            shutil.rmtree(chunk_dir, ignore_errors=True)

        return results
