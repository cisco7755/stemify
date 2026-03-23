"""
main.py
-------
Orchestrator service entry point.

Starts:
  1. Proto stub generation
  2. Prometheus metrics server
  3. Redis client
  4. JobStore
  5. JobPipeline
  6. gRPC server (OrchestratorService)
  7. FastAPI/uvicorn REST + WebSocket server

Default ports:
  gRPC      : 50057
  REST/WS   : 8088
  Prometheus: 9098
"""
import asyncio
import logging
import os
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Proto generation
# ─────────────────────────────────────────────────────────────────────────────

def _generate_proto():
    proto_dir  = os.path.join(os.path.dirname(__file__), "proto")
    stub_file  = os.path.join(proto_dir, "orchestrator_pb2.py")
    proto_file = os.path.join(proto_dir, "orchestrator.proto")

    if os.path.exists(stub_file):
        return

    logger.info("[Proto] generating orchestrator stubs")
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
        logger.info("[Proto] stubs generated")
    except ImportError:
        logger.error("[Proto] grpc_tools not installed")
        sys.exit(1)


def _start_prometheus(port: int):
    try:
        from prometheus_client import start_http_server
        start_http_server(port)
        logger.info("[Prometheus] metrics on port %d", port)
    except ImportError:
        logger.warning("[Prometheus] prometheus_client not installed, skipping")


# ─────────────────────────────────────────────────────────────────────────────
# Null Redis fallback
# ─────────────────────────────────────────────────────────────────────────────

class _NullRedis:
    async def get(self, *a, **kw): return None
    async def set(self, *a, **kw): return None
    async def delete(self, *a, **kw): return None
    async def ping(self): return True


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    _generate_proto()

    from .config      import get_config
    from .job_store   import JobStore
    from .pipeline    import JobPipeline
    from .grpc_server import create_grpc_server
    from .rest_server import create_app

    cfg = get_config()
    _start_prometheus(cfg.prometheus_port)

    # Redis
    try:
        import redis.asyncio as aioredis
        redis_client = aioredis.from_url(cfg.redis_url, decode_responses=False)
        await redis_client.ping()
        logger.info("[Redis] connected: %s", cfg.redis_url)
    except Exception as e:
        logger.warning("[Redis] not available (%s) — using null backend", e)
        redis_client = _NullRedis()

    # Core components
    job_store = JobStore(redis_client)
    pipeline  = JobPipeline(job_store, cfg)

    # gRPC
    grpc_server = await create_grpc_server(job_store, pipeline, redis_client)
    await grpc_server.start()
    logger.info("[gRPC] Orchestrator on port %d", cfg.grpc_port)

    # REST + WebSocket
    import uvicorn
    app = create_app(job_store, pipeline, redis_client)

    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=cfg.rest_port,
        log_level="warning",
        loop="none",
    )
    server = uvicorn.Server(config)
    logger.info("[REST] Orchestrator REST/WS on port %d", cfg.rest_port)

    await asyncio.gather(
        grpc_server.wait_for_termination(),
        server.serve(),
    )


if __name__ == "__main__":
    asyncio.run(main())
