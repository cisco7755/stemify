from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, List
import time


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ChunkAckStatus(str, Enum):
    OK = "ok"
    BACKPRESSURE = "backpressure"
    ERROR = "error"


@dataclass
class ChunkSpec:
    index: int
    start_sample: int
    end_sample: int
    start_time_sec: float
    duration_sec: float
    overlap_samples: int


@dataclass
class JobConfig:
    job_id: str
    input_path: str
    preferred_sample_rate: int = 44100
    first_chunk_duration: float = 1.0
    chunk_duration: float = 10.0
    overlap_percent: float = 0.1
    expected_stems: List[str] = field(default_factory=list)
    durable_ingest: bool = False
    config_hash: str = ""


@dataclass
class JobState:
    job_id: str
    status: JobStatus = JobStatus.PENDING
    last_emitted_chunk: int = -1
    last_acked_chunk: int = -1
    wal_chunks: List[int] = field(default_factory=list)
    total_chunks: int = 0
    duration_sec: float = 0.0
    created_at: float = field(default_factory=time.time)
    error: Optional[str] = None


@dataclass
class CheckpointData:
    job_id: str
    last_emitted_chunk: int
    last_acked_chunk: int
    wal_chunks: List[int]
    config_hash: str
    chunks_emitted: int
    bytes_processed: int
    decode_position_ms: float
