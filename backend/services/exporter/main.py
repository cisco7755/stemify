"""
main.py
-------
Exporter/Render service entry point.

Starts:
  1. Proto stub generation (if not already present)
  2. Prometheus metrics server
  3. Redis client
  4. gRPC server (ExporterService)
  5. FastAPI/uvicorn REST + SSE server

Ports (default):
  gRPC      : 50056
  REST/SSE  : 8087
  Prometheus: 9097
"""
import asyncio
import logging
import os
import subprocess
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Proto stub generation
# ─────────────────────────────────────────────────────────────────────────────

def _generate_proto():
    """Auto-generate pb2 stubs from exporter.proto if not present."""
    proto_dir  = os.path.join(os.path.dirname(__file__), "proto")
    stub_file  = os.path.join(proto_dir, "exporter_pb2.py")
    proto_file = os.path.join(proto_dir, "exporter.proto")

    if os.path.exists(stub_file):
        logger.info("[Proto] stubs already exist, skipping generation")
        return

    logger.info("[Proto] generating stubs from %s", proto_file)
    try:
        from grpc_tools import protoc
        ret = protoc.main([
            "grpc_tools.protoc",
            f"--proto_path={proto_dir}",
            f"--python_out={proto_dir}",
            f"--grpc_python_out={proto_dir}",
            proto_file,
        ])
        if ret != 0:
            logger.error("[Proto] protoc returned %d", ret)
            sys.exit(1)
        logger.info("[Proto] stubs generated successfully")
    except ImportError:
        logger.error("[Proto] grpc_tools not installed — run: pip install grpcio-tools")
        sys.exit(1)


# ─────────────────────────────────────────────────────────────────────────────
# Prometheus
# ─────────────────────────────────────────────────────────────────────────────

def _start_prometheus(port: int):
    try:
        from prometheus_client import start_http_server, Counter, Histogram, Gauge
        start_http_server(port)
        logger.info("[Prometheus] metrics server on port %d", port)
    except ImportError:
        logger.warning("[Prometheus] prometheus_client not installed, skipping")


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    _generate_proto()

    from .config     import get_config
    from .grpc_server import create_grpc_server
    from .rest_server import create_app

    cfg = get_config()

    # Output directory
    os.makedirs(cfg.output_dir, exist_ok=True)

    # Prometheus
    _start_prometheus(cfg.prometheus_port)

    # Redis
    try:
        import redis.asyncio as aioredis
        redis_client = aioredis.from_url(cfg.redis_url, decode_responses=False)
        await redis_client.ping()
        logger.info("[Redis] connected at %s", cfg.redis_url)
    except Exception as e:
        logger.warning("[Redis] not available (%s) — checkpointing disabled", e)
        redis_client = _NullRedis()

    # gRPC
    grpc_server = await create_grpc_server(redis_client)
    await grpc_server.start()
    logger.info("[gRPC] Exporter listening on port %d", cfg.grpc_port)

    # REST (uvicorn)
    import uvicorn
    app = create_app(redis_client, None)

    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=cfg.rest_port,
        log_level="warning",
        loop="none",
    )
    server = uvicorn.Server(config)

    logger.info("[REST] Exporter REST/SSE on port %d", cfg.rest_port)

    await asyncio.gather(
        grpc_server.wait_for_termination(),
        server.serve(),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Null Redis fallback
# ─────────────────────────────────────────────────────────────────────────────

class _NullRedis:
    async def get(self, *a, **kw): return None
    async def set(self, *a, **kw): return None
    async def delete(self, *a, **kw): return None
    async def ping(self): return True


if __name__ == "__main__":
    asyncio.run(main())
