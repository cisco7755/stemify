import os
from dataclasses import dataclass, field
from typing import Optional, List

@dataclass
class SeparatorConfig:
    grpc_port: int = int(os.getenv("GRPC_PORT", "50058"))
    rest_port: int = int(os.getenv("REST_PORT", "8081"))
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    output_dir: str = os.getenv("OUTPUT_DIR", "/tmp/separator_output")
    default_model: str = os.getenv("DEFAULT_MODEL", "htdemucs_6s")
    default_stems: List[str] = field(default_factory=lambda: ["vocals", "drums", "bass", "other"])
    checkpoint_interval_chunks: int = int(os.getenv("CHECKPOINT_INTERVAL_CHUNKS", "10"))
    max_concurrent_jobs: int = int(os.getenv("MAX_CONCURRENT_JOBS", "2"))
    prometheus_port: int = int(os.getenv("PROMETHEUS_PORT", "9091"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

_config: Optional[SeparatorConfig] = None

def get_config() -> SeparatorConfig:
    global _config
    if _config is None:
        _config = SeparatorConfig()
    return _config
