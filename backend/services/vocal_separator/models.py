from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, List, Dict
import time

class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"

@dataclass
class VocalJobConfig:
    job_id: str
    config_hash: str = ""
    mode: str = "LL"
    preferred_sample_rate: int = 44100
    expected_vocal_parts: List[str] = field(default_factory=list)
    model_tag: str = "default"

@dataclass
class JobState:
    job_id: str
    status: JobStatus = JobStatus.PENDING
    last_processed_chunk: int = -1
    parts_produced: Dict[str, int] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    error: Optional[str] = None
