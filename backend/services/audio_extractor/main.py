import asyncio
import logging
import sys
import os


def _generate_proto():
    """Generate gRPC stubs from proto file if not already present."""
    service_dir = os.path.dirname(__file__)
    proto_dir = os.path.join(service_dir, 'proto')
    proto_file = os.path.join(proto_dir, 'extractor.proto')
    pb2_file = os.path.join(service_dir, 'extractor_pb2.py')

    if not os.path.exists(pb2_file):
        import subprocess
        result = subprocess.run(
            [
                sys.executable, '-m', 'grpc_tools.protoc',
                f'--proto_path={proto_dir}',
                f'--python_out={service_dir}',
                f'--grpc_python_out={service_dir}',
                proto_file,
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"protoc failed (exit {result.returncode}):\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}"
            )
        print(f"[Extractor] Generated gRPC stubs from {proto_file}", flush=True)
    else:
        print(f"[Extractor] gRPC stubs already present, skipping generation", flush=True)


_generate_proto()

from .config import get_config
from .wal import WriteAheadLog
from .checkpoint import CheckpointManager
from .observability import start_metrics_server
from .grpc_server import serve_grpc
from .rest_server import app

import uvicorn

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(name)s] %(levelname)s: %(message)s',
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


async def main():
    config = get_config()

    # Start Prometheus metrics server
    start_metrics_server(config.prometheus_port)

    # Init WAL
    wal = WriteAheadLog(config.wal_path)

    # Init checkpoint manager
    checkpoint = CheckpointManager(config.redis_url)
    try:
        await checkpoint.connect()
        logger.info("[Extractor] Connected to Redis checkpoint store")
    except Exception as e:
        logger.warning(f"[Extractor] Redis unavailable, checkpointing disabled: {e}")

    # Start gRPC server
    grpc_task = asyncio.create_task(
        serve_grpc(wal, checkpoint, config.grpc_port)
    )

    # Start REST server
    rest_config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=config.rest_port,
        log_level=config.log_level.lower(),
    )
    rest_server = uvicorn.Server(rest_config)
    rest_task = asyncio.create_task(rest_server.serve())

    logger.info(f"[Extractor] REST API on port {config.rest_port}")
    logger.info(f"[Extractor] gRPC on port {config.grpc_port}")

    try:
        await asyncio.gather(grpc_task, rest_task)
    except KeyboardInterrupt:
        logger.info("[Extractor] Shutting down")
    finally:
        wal.close()
        await checkpoint.close()


if __name__ == "__main__":
    asyncio.run(main())
