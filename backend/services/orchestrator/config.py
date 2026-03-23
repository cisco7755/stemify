"""
config.py
---------
Environment-driven configuration for the Orchestrator service.
"""
import os
from dataclasses import dataclass


@dataclass
class OrchestratorConfig:
    # Ports
    grpc_port:       int  = int(os.getenv("ORCH_GRPC_PORT",       "50057"))
    rest_port:       int  = int(os.getenv("ORCH_REST_PORT",        "8088"))
    prometheus_port: int  = int(os.getenv("ORCH_PROMETHEUS_PORT",  "9098"))

    # Redis
    redis_url:       str  = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Downstream service addresses
    extractor_addr:  str  = os.getenv("EXTRACTOR_ADDR",  "localhost:50053")
    separator_addr:  str  = os.getenv("SEPARATOR_ADDR",  "localhost:50058")
    vocalsep_addr:   str  = os.getenv("VOCALSEP_ADDR",   "localhost:50054")
    modifier_addr:   str  = os.getenv("MODIFIER_ADDR",   "localhost:50055")
    player_rest:     str  = os.getenv("PLAYER_REST",     "http://localhost:8086")
    exporter_addr:   str  = os.getenv("EXPORTER_ADDR",   "localhost:50056")

    # Job lifecycle
    max_concurrent_jobs:  int  = int(os.getenv("ORCH_MAX_JOBS",    "8"))
    job_ttl_sec:          int  = int(os.getenv("ORCH_JOB_TTL",     "86400"))
    backpressure_timeout: float = float(os.getenv("ORCH_BACKPRESSURE_TIMEOUT", "300.0"))

    # Barrier
    barrier_timeout_ms:   int  = int(os.getenv("ORCH_BARRIER_TIMEOUT_MS", "5000"))


_cfg: OrchestratorConfig | None = None


def get_config() -> OrchestratorConfig:
    global _cfg
    if _cfg is None:
        _cfg = OrchestratorConfig()
    return _cfg
