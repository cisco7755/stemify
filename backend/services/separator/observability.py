import logging
import time
from contextlib import contextmanager
from prometheus_client import Counter, Histogram, Gauge, start_http_server

logger = logging.getLogger(__name__)

chunks_processed = Counter('separator_chunks_processed_total', 'Chunks processed', ['stem_id'])
inference_latency = Histogram('separator_inference_latency_seconds', 'Inference latency', ['model_name'],
    buckets=[0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0])
active_jobs = Gauge('separator_active_jobs_count', 'Active jobs')
storage_write_latency = Histogram('separator_storage_write_latency_seconds', 'Storage write latency',
    buckets=[0.001, 0.01, 0.05, 0.1, 0.5])
jobs_started = Counter('separator_jobs_started_total', 'Jobs started')
jobs_completed = Counter('separator_jobs_completed_total', 'Jobs completed')
jobs_failed = Counter('separator_jobs_failed_total', 'Jobs failed', ['reason'])

def start_metrics_server(port: int) -> None:
    try:
        start_http_server(port)
        logger.info(f"Prometheus metrics on port {port}")
    except Exception as e:
        logger.warning(f"Could not start metrics server: {e}")

@contextmanager
def track_latency(histogram):
    start = time.perf_counter()
    try:
        yield
    finally:
        histogram.observe(time.perf_counter() - start)
