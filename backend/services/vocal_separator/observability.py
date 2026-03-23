import logging
import time
from contextlib import contextmanager
from prometheus_client import Counter, Histogram, Gauge, start_http_server

logger = logging.getLogger(__name__)

chunks_processed = Counter('vocalsep_chunks_processed_total', 'Chunks processed', ['vocal_part'])
inference_latency = Histogram('vocalsep_inference_latency_seconds', 'Inference latency',
    buckets=[0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0])
active_jobs = Gauge('vocalsep_active_jobs_count', 'Active jobs')
jobs_started = Counter('vocalsep_jobs_started_total', 'Jobs started')
jobs_completed = Counter('vocalsep_jobs_completed_total', 'Jobs completed')
jobs_failed = Counter('vocalsep_jobs_failed_total', 'Jobs failed', ['reason'])
errors_total = Counter('vocalsep_errors_total', 'Errors', ['error_type'])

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
