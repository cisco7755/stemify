from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, List, Set
import time

class SessionState(str, Enum):
    IDLE = "idle"
    BUFFERING = "buffering"
    PLAYING = "playing"
    PAUSED = "paused"
    SEEKING = "seeking"
    ENDED = "ended"

class PlaybackCommand(str, Enum):
    PLAY = "play"
    PAUSE = "pause"
    STOP = "stop"
    SEEK = "seek"
    SET_VOLUME = "set_volume"
    MUTE = "mute"
    UNMUTE = "unmute"
    SET_STEM_VOLUME = "set_stem_volume"

@dataclass
class StemBufferEntry:
    chunk_index: int
    storage_ref: str
    checksum: str
    start_time_sec: float
    duration_sec: float
    sample_rate: int
    channels: int
    is_last: bool = False

@dataclass
class ChunkBarrier:
    """Tracks which stems have arrived for a given chunk_index."""
    chunk_index: int
    expected_stems: Set[str]
    arrived_stems: Dict[str, StemBufferEntry] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    @property
    def is_satisfied(self) -> bool:
        return self.expected_stems.issubset(set(self.arrived_stems.keys()))

    @property
    def age_ms(self) -> float:
        return (time.time() - self.created_at) * 1000

@dataclass
class PlaybackSession:
    session_id: str
    job_id: str
    expected_stems: List[str]
    state: SessionState = SessionState.IDLE
    current_chunk: int = 0
    master_volume: float = 1.0
    stem_volumes: Dict[str, float] = field(default_factory=dict)
    muted_stems: Set[str] = field(default_factory=set)
    # Jitter buffer: chunk_index -> barrier
    barriers: Dict[int, ChunkBarrier] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    clock_offset_sec: float = 0.0   # master playback clock
    wall_start_ms: float = 0.0      # wall time when play() was called
