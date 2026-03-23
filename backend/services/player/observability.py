import logging
import time
from contextlib import contextmanager
from prometheus_client import Counter, Histogram, Gauge, start_http_server

logger = logging.getLogger(__name__)

active_sessions = Gauge('player_sessions_active', 'Active playback sessions')
buffer_seconds = Gauge('player_buffer_seconds', 'Buffer depth in seconds', ['session_id'])
playback_latency = Histogram('player_playback_latency_ms', 'Play→first-audio latency ms',
    buckets=[50, 100, 200, 300, 500, 750, 1000, 2000])
chunks_requested = Counter('player_chunks_requested_total', 'Chunks requested')
chunks_served = Counter('player_chunks_served_total', 'Chunks served')
barrier_wait = Histogram('player_barrier_wait_seconds', 'Time waiting for barrier',
    buckets=[0.01, 0.05, 0.1, 0.2, 0.5, 1.0])
cache_hit_ratio = Gauge('player_cache_hit_ratio', 'Chunk cache hit ratio')
ws_connections = Gauge('player_ws_connections_active', 'Active WebSocket connections')

def start_metrics_server(port: int) -> None:
    try:
        start_http_server(port)
        logger.info(f"Prometheus metrics on port {port}")
    except Exception as e:
        logger.warning(f"Could not start metrics: {e}")

@contextmanager
def track_latency(histogram):
    start = time.perf_counter()
    try:
        yield
    finally:
        histogram.observe(time.perf_counter() - start)
