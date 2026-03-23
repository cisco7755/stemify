import asyncio
import logging
import sys
import os


def _generate_proto():
    proto_dir = os.path.join(os.path.dirname(__file__), 'proto')
    out_dir = os.path.dirname(__file__)
    if not os.path.exists(os.path.join(out_dir, 'separator_pb2.py')):
        import subprocess
        subprocess.run([
            sys.executable, '-m', 'grpc_tools.protoc',
            f'--proto_path={proto_dir}',
            f'--python_out={out_dir}',
            f'--grpc_python_out={out_dir}',
            os.path.join(proto_dir, 'separator.proto'),
        ], check=True)


_generate_proto()

from .config import get_config
from .processor import StemProcessor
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
    os.makedirs(config.output_dir, exist_ok=True)

    start_metrics_server(config.prometheus_port)

    processor = StemProcessor(output_dir=config.output_dir, model=config.default_model)

    checkpoint = CheckpointManager(config.redis_url)
    try:
        await checkpoint.connect()
        logger.info("[Separator] Redis connected")
    except Exception as e:
        logger.warning(f"[Separator] Redis unavailable: {e}")

    grpc_task = asyncio.create_task(
        serve_grpc(processor, checkpoint, config.output_dir, config.grpc_port)
    )
    rest_cfg = uvicorn.Config(app, host="0.0.0.0", port=config.rest_port,
                               log_level=config.log_level.lower())
    rest_task = asyncio.create_task(uvicorn.Server(rest_cfg).serve())

    logger.info(f"[Separator] gRPC :{config.grpc_port}  REST :{config.rest_port}")
    try:
        await asyncio.gather(grpc_task, rest_task)
    except KeyboardInterrupt:
        pass
    finally:
        await checkpoint.close()


if __name__ == "__main__":
    asyncio.run(main())
