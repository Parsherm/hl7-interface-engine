"""Start the interface engine.

Run from the project folder:   python -m engine.main
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import yaml

import uvicorn

from engine.dashboard.app import create_app
from engine.engine import InterfaceEngine
from engine.mllp import start_listener

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Docker points this at docker/routes.yaml; locally the default is used.
CONFIG_PATH = PROJECT_ROOT / os.environ.get("HL7_ENGINE_CONFIG", "routes.yaml")
log = logging.getLogger("engine")


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


async def run() -> None:
    config = load_config()
    engine = InterfaceEngine(config)
    engine.start()
    inbound = config["inbound"]
    server = await start_listener(engine.handle_message, inbound["host"], inbound["port"])

    # The dashboard runs in the same process and event loop as the listener,
    # reading the same message store.
    dash = config.get("dashboard", {})
    web = uvicorn.Server(uvicorn.Config(
        create_app(engine, config), host=dash.get("host", "127.0.0.1"),
        port=dash.get("port", 8080), log_level="warning"))
    log.info("Dashboard on http://%s:%s", dash.get("host", "127.0.0.1"), dash.get("port", 8080))
    try:
        async with server:
            await asyncio.gather(server.serve_forever(), web.serve())
    finally:
        engine.stop()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)   # hide per-request lines
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("Engine stopped")
