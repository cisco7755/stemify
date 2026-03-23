import os
import logging
import numpy as np
import soundfile as sf
from typing import Dict, Generator, List, Tuple

logger = logging.getLogger(__name__)


class StemProcessor:
    """
    GPU-accelerated stem separation using Demucs.

    Uses MPS (Apple Silicon), CUDA, or CPU — whichever is available.
    The model is loaded once and reused across all jobs.

    Primary API: separate_file_segments()
      Reads an audio file directly, processes it in segments using Demucs's
      own segmentation (no PCM-over-gRPC), and yields per-segment results
      ready for streaming back to the client.
    """

    def __init__(self, output_dir: str, model: str = "htdemucs_6s"):
        self.output_dir = output_dir
        self.model_name = model
        os.makedirs(output_dir, exist_ok=True)

        self._demucs_model = None
        self._device        = None

    # ── Device + model ────────────────────────────────────────────────────────

    def _get_device(self):
        import torch
        if self._device is None:
            if torch.backends.mps.is_available():
                self._device = torch.device("mps")
                logger.info("[Processor] using Apple Silicon GPU (MPS)")
            elif torch.cuda.is_available():
                self._device = torch.device("cuda")
                logger.info("[Processor] using CUDA GPU")
            else:
                self._device = torch.device("cpu")
                logger.warning("[Processor] no GPU found — using CPU (slow!)")
        return self._device

    def _get_model(self):
        if self._demucs_model is None:
            import torch
            from demucs.pretrained import get_model
            logger.info("[Processor] loading Demucs '%s'…", self.model_name)
            m = get_model(self.model_name)
            m.eval()
            m.to(self._get_device())
            self._demucs_model = m
            logger.info("[Processor] model ready on %s", self._get_device())
        return self._demucs_model

    # ── Core inference ────────────────────────────────────────────────────────

    def _run_segment(self, audio: np.ndarray, sr: int) -> Dict[str, Tuple[np.ndarray, int]]:
        """
        Run Demucs on a [channels, samples] float32 segment.
        Returns stem_name -> ([channels, samples], sr).
        Resamples if the file SR doesn't match the model SR.
        """
        import torch
        from demucs.apply import apply_model

        model  = self._get_model()
        device = self._get_device()

        model_sr = getattr(model, "samplerate", 44100)
        if sr != model_sr:
            import resampy
            audio = resampy.resample(audio, sr, model_sr, axis=-1)
            sr = model_sr

        wav = torch.from_numpy(audio).float()
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        wav = wav.unsqueeze(0).to(device)   # [1, channels, samples]

        with torch.no_grad():
            sources = apply_model(model, wav, overlap=0.1, shifts=0)
            sources = sources[0].cpu()       # [n_stems, channels, samples]

        return {
            name: (sources[i].numpy(), sr)
            for i, name in enumerate(model.sources)
        }

    # ── Public API ─────────────────────────────────────────────────────────────

    def separate_file_segments(
        self,
        file_path: str,
        segment_sec: int = 30,
    ) -> Generator[Tuple[int, float, float, Dict[str, Tuple[np.ndarray, int]]], None, None]:
        """
        Read *file_path* directly and separate it in segments.

        Yields (segment_index, start_sec, duration_sec, stem_results) for each
        segment as soon as it is ready, enabling streaming playback.

        stem_results: stem_id -> ([channels, samples], sample_rate)
        """
        logger.info("[Processor] loading '%s'", file_path)
        audio, sr = sf.read(file_path, dtype="float32", always_2d=True)
        audio = audio.T                         # [channels, samples]
        channels, total = audio.shape
        segment_samples = segment_sec * sr
        n_segments = max(1, (total + segment_samples - 1) // segment_samples)

        logger.info(
            "[Processor] %d segments × %ds  |  total %.1fs  |  device=%s",
            n_segments, segment_sec, total / sr, self._get_device(),
        )

        for i in range(n_segments):
            start  = i * segment_samples
            end    = min(start + segment_samples, total)
            seg    = audio[:, start:end]
            dur    = (end - start) / sr

            stems  = self._run_segment(seg, sr)
            logger.info("[Processor] segment %d/%d done — stems: %s",
                        i + 1, n_segments, list(stems.keys()))
            yield i, start / sr, dur, stems
