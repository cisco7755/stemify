import os
from dataclasses import dataclass, field
from typing import Optional, List

@dataclass
class VocalSeparatorConfig:
    grpc_port: int = int(os.getenv("GRPC_PORT", "50054"))
    rest_port: int = int(os.getenv("REST_PORT", "8084"))
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    output_dir: str = os.getenv("OUTPUT_DIR", "/tmp/vocal_separator_output")
    default_mode: str = os.getenv("DEFAULT_MODE", "LL")  # HA or LL
    checkpoint_interval_chunks: int = int(os.getenv("CHECKPOINT_INTERVAL_CHUNKS", "10"))
    prometheus_port: int = int(os.getenv("PROMETHEUS_PORT", "9094"))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    # Supported vocal parts
    supported_parts: List[str] = field(default_factory=lambda: [
        "lead", "backing", "soprano", "alto", "tenor", "bass", "harmony", "whisper"
    ])

_config: Optional[VocalSeparatorConfig] = None

def get_config() -> VocalSeparatorConfig:
    global _config
    if _config is None:
        _config = VocalSeparatorConfig()
    return _config
