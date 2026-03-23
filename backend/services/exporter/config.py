"""
config.py
---------
Environment-driven configuration for the Exporter/Render service.
"""
import os
from dataclasses import dataclass, field


@dataclass
class ExporterConfig:
    # Ports
    grpc_port:        int    = int(os.getenv("EXPORTER_GRPC_PORT",        "50056"))
    rest_port:        int    = int(os.getenv("EXPORTER_REST_PORT",        "8087"))
    prometheus_port:  int    = int(os.getenv("EXPORTER_PROMETHEUS_PORT",  "9097"))

    # Redis
    redis_url:        str    = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Storage
    output_dir:       str    = os.getenv("EXPORTER_OUTPUT_DIR", "/tmp/exporter_out")
    stems_base_dir:   str    = os.getenv("STEMS_BASE_DIR",      "/tmp/separator_out")

    # Render defaults
    default_chunk_overlap_ms:  int   = int(os.getenv("EXPORTER_OVERLAP_MS", "50"))
    default_checkpoint_interval: int = int(os.getenv("EXPORTER_CHECKPOINT_INTERVAL", "10"))
    max_concurrent_renders:    int   = int(os.getenv("EXPORTER_MAX_CONCURRENT", "4"))

    # DSP
    default_sr:       int    = int(os.getenv("EXPORTER_DEFAULT_SR", "44100"))
    worker_threads:   int    = int(os.getenv("EXPORTER_WORKERS", "4"))

    # Signed URL / local path TTL refresh
    url_ttl_refresh_sec: int = int(os.getenv("EXPORTER_URL_TTL_REFRESH", "300"))


_cfg: ExporterConfig | None = None


def get_config() -> ExporterConfig:
    global _cfg
    if _cfg is None:
        _cfg = ExporterConfig()
    return _cfg
