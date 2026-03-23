from pydantic import BaseModel, Field
from typing import Optional, Dict, List
from enum import Enum
from datetime import datetime


class SeparationMethod(str, Enum):
    optimized = "optimized"
    demucs = "demucs"


class JobStatus(str, Enum):
    queued = "queued"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class StemInfo(BaseModel):
    name: str
    filename: str
    size_bytes: int
    duration: Optional[float] = None
    sample_rate: Optional[int] = None
    channels: Optional[int] = None


class JobResponse(BaseModel):
    id: str
    filename: str
    method: str
    demucs_model: Optional[str] = None
    status: str
    progress: int = Field(default=0, ge=0, le=100)
    message: str = ""
    stems: List[StemInfo] = []
    created_at: str
    updated_at: str
    error: Optional[str] = None
