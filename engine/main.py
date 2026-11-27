"""Start the interface engine.

Run from the project folder:   python -m engine.main
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import yaml

from engine.engine import InterfaceEngine
from engine.mllp import start_listener

CONFIG_PATH = Path(__file__).resolve().parent.parent / "routes.yaml"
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
    try:
        async with server:
            await server.serve_forever()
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
