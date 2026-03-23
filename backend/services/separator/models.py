from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List, Dict
import time

class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

@dataclass
class SeparatorJobConfig:
    job_id: str
    config_hash: str = ""
    preferred_sample_rate: int = 44100
    expected_stems: List[str] = field(default_factory=list)
    vocal_split: bool = False
    demucs_model: str = "htdemucs_6s"
    first_chunk_duration: float = 1.0

@dataclass
class JobState:
    job_id: str
    status: JobStatus = JobStatus.PENDING
    last_processed_chunk: int = -1
    chunks_completed: List[int] = field(default_factory=list)
    stems_produced: Dict[str, int] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    error: Optional[str] = None
    total_chunks: int = 0
