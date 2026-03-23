import logging
import time
from contextlib import contextmanager
from prometheus_client import Counter, Histogram, Gauge, start_http_server

logger = logging.getLogger(__name__)

active_sessions = Gauge('modifier_active_sessions_count', 'Active sessions')
sessions_created = Counter('modifier_sessions_created_total', 'Sessions created')
chunks_processed = Counter('modifier_chunks_processed_total', 'Chunks processed', ['stem_id', 'cached'])
process_latency = Histogram('modifier_process_latency_seconds', 'Processing latency',
    ['stem_id'], buckets=[0.01, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0])
cache_hits = Counter('modifier_cache_hits_total', 'Cache hits', ['tier'])
cache_misses = Counter('modifier_cache_misses_total', 'Cache misses')
config_deltas_applied = Counter('modifier_config_deltas_applied_total', 'Config deltas', ['field'])
save_requests = Counter('modifier_save_requests_total', 'Save requests', ['status'])

def start_metrics_server(port: int) -> None:
    try:
        start_http_server(port)
        logger.info(f"Prometheus metrics on port {port}")
    except Exception as e:
        logger.warning(f"Could not start metrics: {e}")

@contextmanager
def track_latency(histogram, **labels):
    start = time.perf_counter()
    try:
        yield
    finally:
        histogram.observe(time.perf_counter() - start)
