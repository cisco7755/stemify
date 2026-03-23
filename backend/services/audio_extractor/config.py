import os
from dataclasses import dataclass, field
from typing import Optional

@dataclass
class ExtractorConfig:
    # Server
    grpc_port: int = int(os.getenv("GRPC_PORT", "50053"))
    rest_port: int = int(os.getenv("REST_PORT", "8083"))

    # Audio
    default_sample_rate: int = 44100
    default_chunk_duration: float = 10.0
    first_chunk_duration: float = 1.0
    overlap_percent: float = 0.1
    max_file_size_bytes: int = 2 * 1024 * 1024 * 1024  # 2GB

    # WAL
    wal_path: str = os.getenv("WAL_PATH", "/tmp/extractor_wal")

    # Redis
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    checkpoint_interval_chunks: int = 100

    # Backpressure
    max_memory_buffer_chunks: int = 16

    # Observability
    prometheus_port: int = int(os.getenv("PROMETHEUS_PORT", "9093"))
    otel_endpoint: str = os.getenv("OTEL_ENDPOINT", "http://localhost:4318")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    # Allowed formats
    allowed_extensions: tuple = ('.mp3', '.aac', '.flac', '.wav', '.alac',
                                  '.opus', '.ogg', '.wma', '.m4a', '.aiff',
                                  '.mp4', '.mkv', '.mov', '.avi', '.webm',
                                  '.flv', '.3gp', '.m4v', '.ts')

_config: Optional[ExtractorConfig] = None

def get_config() -> ExtractorConfig:
    global _config
    if _config is None:
        _config = ExtractorConfig()
    return _config
