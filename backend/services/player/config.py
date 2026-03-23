import os
from dataclasses import dataclass, field
from typing import Optional

@dataclass
class PlayerConfig:
    rest_port: int = int(os.getenv("REST_PORT", "8086"))
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    buffer_chunks: int = int(os.getenv("BUFFER_CHUNKS", "3"))
    sync_release_timeout_ms: int = int(os.getenv("SYNC_RELEASE_TIMEOUT_MS", "500"))
    prometheus_port: int = int(os.getenv("PROMETHEUS_PORT", "9096"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    max_sessions: int = int(os.getenv("MAX_SESSIONS", "50"))
    chunk_serve_timeout_sec: float = float(os.getenv("CHUNK_SERVE_TIMEOUT_SEC", "30.0"))

_config: Optional[PlayerConfig] = None

def get_config() -> PlayerConfig:
    global _config
    if _config is None:
        _config = PlayerConfig()
    return _config
