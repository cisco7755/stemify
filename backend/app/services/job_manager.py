import asyncio
import uuid
import os
import shutil
import subprocess
import tempfile
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

JOBS_DIR = Path(tempfile.gettempdir()) / "music_separator_jobs"
JOBS_DIR.mkdir(exist_ok=True)

UPLOAD_DIR = JOBS_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

_executor = ThreadPoolExecutor(max_workers=2)


class Job:
    def __init__(self, job_id: str, filename: str, input_path: str,
                 method: str, demucs_model: Optional[str] = None):
        self.id = job_id
        self.filename = filename
        self.input_path = input_path
        self.method = method
        self.demucs_model = demucs_model
        self.status = "queued"
        self.progress = 0
        self.message = "Queued for processing"
        self.stems: List[dict] = []
        self.error: Optional[str] = None
        self.created_at = datetime.utcnow()
        self.updated_at = datetime.utcnow()
        self.output_dir = str(JOBS_DIR / job_id)
        self._subscribers: List[asyncio.Queue] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_loop(self):
        if self._loop is None:
            try:
                self._loop = asyncio.get_event_loop()
            except RuntimeError:
                pass
        return self._loop

    def update(self, status: Optional[str] = None, progress: Optional[int] = None,
               message: Optional[str] = None, error: Optional[str] = None):
        if status is not None:
            self.status = status
        if progress is not None:
            self.progress = max(0, min(100, progress))
        if message is not None:
            self.message = message
        if error is not None:
            self.error = error
        self.updated_at = datetime.utcnow()
        self._push_event()

    def _push_event(self):
        event = self.to_dict()
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass
            except Exception:
                pass

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        if q in self._subscribers:
            self._subscribers.remove(q)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "filename": self.filename,
            "method": self.method,
            "demucs_model": self.demucs_model,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "stems": self.stems,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "error": self.error,
        }


class JobManager:
    def __init__(self):
        self._jobs: Dict[str, Job] = {}
        self._main_loop: Optional[asyncio.AbstractEventLoop] = None

    def _store_loop(self):
        try:
            self._main_loop = asyncio.get_event_loop()
        except RuntimeError:
            pass

    def create_job(self, filename: str, input_path: str,
                   method: str, demucs_model: Optional[str] = None) -> Job:
        job_id = str(uuid.uuid4())
        job = Job(job_id, filename, input_path, method, demucs_model)
        os.makedirs(job.output_dir, exist_ok=True)
        self._jobs[job_id] = job
        return job

    def get_job(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def list_jobs(self) -> List[Job]:
        return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def delete_job(self, job_id: str) -> bool:
        job = self._jobs.pop(job_id, None)
        if job:
            shutil.rmtree(job.output_dir, ignore_errors=True)
            try:
                if os.path.exists(job.input_path):
                    os.remove(job.input_path)
            except Exception:
                pass
            return True
        return False

    async def run_job(self, job: Job):
        self._store_loop()
        job._loop = self._main_loop
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(_executor, self._run_sync, job)

    def _run_sync(self, job: Job):
        t0 = time.time()
        logger.info(f"[JOB {job.id[:8]}] ▶ START  method={job.method}  file={job.filename}")
        try:
            job.update(status="processing", progress=5, message="Starting separation...")

            def progress_cb(message: str, pct):
                pct = int(pct or 0)
                pct = max(5, min(95, pct))
                elapsed = time.time() - t0
                logger.info(f"[JOB {job.id[:8]}] {pct:3d}%  {elapsed:6.1f}s  {message}")
                loop = job._get_loop()
                if loop and loop.is_running():
                    loop.call_soon_threadsafe(job.update, None, pct, message)
                else:
                    job.update(None, pct, message)

            if job.method == "optimized":
                self._run_optimized(job, progress_cb)
            else:
                self._run_demucs(job, progress_cb)

            stems = self._collect_stems(job.output_dir)
            job.stems = stems
            total = time.time() - t0
            logger.info(f"[JOB {job.id[:8]}] ✓ DONE  {total:.1f}s  stems={[s['name'] for s in stems]}")
            job.update(status="completed", progress=100, message="Separation complete!")

        except Exception as e:
            elapsed = time.time() - t0
            logger.exception(f"[JOB {job.id[:8]}] ✗ FAILED at {elapsed:.1f}s — {e}")
            job.update(status="failed", message=f"Error: {str(e)}", error=str(e))

    def _run_optimized(self, job: Job, progress_cb):
        # "Optimized" = htdemucs_6s (6 real stems) + voice-type sub-separation
        self._run_demucs_with_model(job, progress_cb, model="htdemucs_6s")

    def _run_demucs(self, job: Job, progress_cb):
        model = job.demucs_model or "htdemucs_6s"
        self._run_demucs_with_model(job, progress_cb, model=model)

    def _run_demucs_with_model(self, job: Job, progress_cb, model: str):
        from app.services.demucs_processor import DemucsProcessor
        from app.services.vocal_separator import VocalSeparator
        from app.services.drum_separator import separate_drum_parts

        proc = DemucsProcessor(progress_callback=progress_cb)
        success = proc.separate_stems(job.input_path, model)
        if not success:
            raise RuntimeError("Demucs separation failed — check logs for details")

        stems_dir = os.path.join(job.output_dir, "stems")
        os.makedirs(stems_dir, exist_ok=True)

        vocal_wav_path = None
        drums_wav_path = None
        other_wav_path = None

        for stem_name in proc.separated_stems:
            out_path = os.path.join(stems_dir, f"{stem_name}.wav")
            proc.export_individual_stem(stem_name, out_path)
            out_path = self._wav_to_ogg(out_path)
            logger.info(f"[JOB {job.id[:8]}] exported stem: {stem_name} -> {out_path}")
            slug = stem_name.lower()
            if slug in ("vocals", "vocal"):
                vocal_wav_path = out_path
            elif slug in ("drums", "drum"):
                drums_wav_path = out_path
            elif slug == "other":
                other_wav_path = out_path

        proc.cleanup_temp_files()

        # ── Voice type sub-separation ──────────────────────────────────
        if vocal_wav_path and os.path.exists(vocal_wav_path):
            progress_cb("Separating voice types (soprano/alto/tenor/bass)…", 82)
            try:
                sep = VocalSeparator()
                sep.separate_voice_types(vocal_wav_path, job.output_dir)
                logger.info(f"[JOB {job.id[:8]}] voice type separation done")
            except Exception as ve:
                logger.warning(f"[JOB {job.id[:8]}] voice separation skipped: {ve}")

        # ── Drum parts sub-separation ──────────────────────────────────
        if drums_wav_path and os.path.exists(drums_wav_path):
            progress_cb("Separating drum parts (kick/snare/hihat/cymbal/toms)…", 90)
            try:
                drum_out = os.path.join(job.output_dir, "drum_parts")
                separate_drum_parts(drums_wav_path, drum_out)
                logger.info(f"[JOB {job.id[:8]}] drum parts separation done")
            except Exception as de:
                logger.warning(f"[JOB {job.id[:8]}] drum separation skipped: {de}")

        # ── Extract guitar/piano from "other" when using 4-stem model ──
        # (htdemucs_6s already separates guitar+piano natively)
        if other_wav_path and os.path.exists(other_wav_path) and "6s" not in model:
            progress_cb("Extracting guitar/piano from other…", 94)
            try:
                self._extract_other_instruments(other_wav_path, stems_dir, job.id)
            except Exception as oe:
                logger.warning(f"[JOB {job.id[:8]}] other extraction skipped: {oe}")

    def _wav_to_ogg(self, wav_path: str) -> str:
        """Convert wav_path → same path with .ogg extension. Returns ogg path on success, wav_path on failure."""
        ogg_path = os.path.splitext(wav_path)[0] + ".ogg"
        try:
            result = subprocess.run(
                ["ffmpeg", "-y", "-i", wav_path,
                 "-c:a", "libvorbis", "-q:a", "6",
                 "-ac", "2", ogg_path],
                capture_output=True, timeout=120,
            )
            if result.returncode == 0 and os.path.exists(ogg_path):
                os.remove(wav_path)
                return ogg_path
        except Exception as e:
            logger.warning(f"OGG conversion failed for {wav_path}: {e}")
        return wav_path

    def _extract_other_instruments(self, other_wav: str, stems_dir: str, job_id: str):
        """
        For 4-stem models where guitar/piano end up in 'other':
        run a fast STFT frequency-band split to extract guitar and piano.
        """
        import librosa, soundfile as sf, numpy as np
        audio, sr = librosa.load(other_wav, sr=44100, mono=False)
        if audio.ndim == 1:
            audio = np.array([audio, audio])
        mono = np.mean(audio, axis=0)
        n_fft, hop = 2048, 512
        stft  = librosa.stft(mono, n_fft=n_fft, hop_length=hop)
        mag   = np.abs(stft)
        phase = np.angle(stft)
        freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)

        def band_stft(lo, hi):
            m = np.zeros_like(mag)
            m[(freqs >= lo) & (freqs <= hi)] = 1.0
            return (mag * m) * np.exp(1j * phase)

        def save(name, s):
            a = librosa.istft(s, hop_length=hop)
            mx = np.max(np.abs(a))
            if mx < 0.01: return
            a = a / mx * 0.85
            wav_out = os.path.join(stems_dir, f"{name}.wav")
            sf.write(wav_out, np.column_stack([a, a]), sr)
            self._wav_to_ogg(wav_out)
            logger.info(f"[JOB {job_id[:8]}] extracted {name} from other")

        # Guitar: 300 Hz – 6 kHz (melodic mid-range)
        save("guitar", band_stft(300, 6000))
        # Piano: 80 Hz – 4 kHz (wide harmonic range)
        save("piano",  band_stft(80, 4000))

    def _collect_stems(self, output_dir: str) -> List[dict]:
        # Directory → group mapping
        GROUP_MAP = {
            "stems":       "main",
            "voice_types": "vocals",
            "drum_parts":  "drums",
        }
        stems = []
        for root, _, files in os.walk(output_dir):
            for f in sorted(files):
                if not f.endswith((".wav", ".mp3", ".flac", ".ogg")):
                    continue
                full = os.path.join(root, f)
                rel  = os.path.relpath(full, output_dir)
                # rel looks like "stems/vocals.wav" or "drum_parts/kick.wav"
                folder = rel.split(os.sep)[0] if os.sep in rel else "stems"
                group  = GROUP_MAP.get(folder, folder)
                stems.append({
                    "name":       os.path.splitext(f)[0].replace("_", " ").title(),
                    "filename":   rel,
                    "size_bytes": os.path.getsize(full),
                    "group":      group,
                })
        return stems


job_manager = JobManager()
