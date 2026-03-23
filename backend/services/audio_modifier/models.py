from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List, Dict, Any
import hashlib
import json
import time

class SessionStatus(str, Enum):
    ACTIVE = "active"
    SAVING = "saving"
    CLOSED = "closed"

@dataclass
class EQBandConfig:
    type: str = "peak"  # low_shelf, peak, high_shelf
    frequency_hz: float = 1000.0
    gain_db: float = 0.0
    q_factor: float = 1.0

@dataclass
class StemConfig:
    stem_id: str
    gain_db: float = 0.0
    muted: bool = False
    pan: float = 0.0
    pitch_semitones: float = 0.0
    tempo_factor: float = 1.0
    preserve_formants: bool = True
    eq_bands: List[EQBandConfig] = field(default_factory=list)
    reverb_mix: float = 0.0
    delay_time_ms: float = 0.0
    delay_feedback: float = 0.0

    def to_hash_str(self) -> str:
        d = {
            "stem_id": self.stem_id,
            "gain_db": self.gain_db,
            "muted": self.muted,
            "pan": self.pan,
            "pitch_semitones": self.pitch_semitones,
            "tempo_factor": self.tempo_factor,
            "preserve_formants": self.preserve_formants,
            "eq_bands": [(b.type, b.frequency_hz, b.gain_db, b.q_factor) for b in self.eq_bands],
            "reverb_mix": self.reverb_mix,
            "delay_time_ms": self.delay_time_ms,
            "delay_feedback": self.delay_feedback,
        }
        return json.dumps(d, sort_keys=True)


@dataclass
class ConfigSnapshot:
    config_hash: str
    stems: Dict[str, StemConfig] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    @staticmethod
    def compute_hash(stems: Dict[str, StemConfig]) -> str:
        raw = json.dumps(
            {sid: cfg.to_hash_str() for sid, cfg in sorted(stems.items())},
            sort_keys=True
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class Session:
    session_id: str
    job_id: str
    config: ConfigSnapshot
    status: SessionStatus = SessionStatus.ACTIVE
    created_at: float = field(default_factory=time.time)
    pending_config: Optional[ConfigSnapshot] = None
    transition_chunk: Optional[int] = None


@dataclass
class CacheKey:
    job_id: str
    stem_id: str
    chunk_index: int
    config_hash: str

    def to_str(self) -> str:
        return f"{self.job_id}:{self.stem_id}:{self.chunk_index}:{self.config_hash}"
