import os
from dataclasses import dataclass, field
from typing import Optional

@dataclass
class ModifierConfig:
    grpc_port: int = int(os.getenv("GRPC_PORT", "50055"))
    rest_port: int = int(os.getenv("REST_PORT", "8085"))
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    cache_dir: str = os.getenv("CACHE_DIR", "/tmp/modifier_cache")
    memory_cache_size_mb: int = int(os.getenv("MEMORY_CACHE_SIZE_MB", "512"))
    max_concurrent_sessions: int = int(os.getenv("MAX_CONCURRENT_SESSIONS", "20"))
    prometheus_port: int = int(os.getenv("PROMETHEUS_PORT", "9095"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    prefetch_lookahead: int = int(os.getenv("PREFETCH_LOOKAHEAD", "5"))

_config: Optional[ModifierConfig] = None

def get_config() -> ModifierConfig:
    global _config
    if _config is None:
        _config = ModifierConfig()
    return _config
