import logging
import time
from contextlib import contextmanager
from prometheus_client import Counter, Histogram, Gauge, start_http_server

logger = logging.getLogger(__name__)

# -- Prometheus metrics -------------------------------------------------------
jobs_started = Counter('extractor_jobs_started_total', 'Jobs started', ['format'])
jobs_completed = Counter('extractor_jobs_completed_total', 'Jobs completed', ['format'])
jobs_failed = Counter('extractor_jobs_failed_total', 'Jobs failed', ['error_code'])

first_chunk_latency = Histogram(
    'extractor_first_chunk_latency_seconds',
    'Time to emit first chunk after job start',
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0]
)
chunk_emit_latency = Histogram(
    'extractor_chunk_emit_latency_seconds',
    'Time to emit each chunk',
    buckets=[0.001, 0.005, 0.01, 0.05, 0.1, 0.5]
)
active_jobs = Gauge('extractor_active_jobs_count', 'Currently active jobs')
chunks_emitted = Counter('extractor_chunks_emitted_total', 'Chunks emitted', ['job_id'])
bytes_decoded = Counter('extractor_bytes_decoded_total', 'Bytes decoded', ['codec'])

backpressure_events = Counter('extractor_backpressure_events_total', 'Backpressure events', ['job_id'])
wal_writes = Counter('extractor_wal_writes_total', 'WAL writes', ['job_id'])
wal_write_latency = Histogram(
    'extractor_wal_write_latency_seconds',
    'WAL write latency',
    buckets=[0.001, 0.005, 0.01, 0.05, 0.1]
)
wal_size_bytes = Gauge('extractor_wal_size_bytes', 'WAL size in bytes', ['job_id'])

decode_errors = Counter('extractor_decode_errors_total', 'Decode errors', ['codec', 'error_type'])
retransmit_requests = Counter('extractor_retransmit_requests_total', 'Retransmit requests', ['job_id'])


def start_metrics_server(port: int) -> None:
    try:
        start_http_server(port)
        logger.info(f"Prometheus metrics server started on port {port}")
    except Exception as e:
        logger.warning(f"Could not start metrics server on port {port}: {e}")


@contextmanager
def track_latency(histogram):
    """Context manager to track operation latency."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        histogram.observe(elapsed)
