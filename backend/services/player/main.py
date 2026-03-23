import asyncio
import logging
import sys
import os

from .config import get_config
from .observability import start_metrics_server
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
    start_metrics_server(config.prometheus_port)

    server_config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=config.rest_port,
        log_level=config.log_level.lower(),
        ws="websockets",
    )
    server = uvicorn.Server(server_config)

    logger.info(f"[Player] HTTP+WS on :{config.rest_port}")
    try:
        await server.serve()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    asyncio.run(main())
