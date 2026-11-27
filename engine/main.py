"""Start the interface engine.

Run from the project folder:   python -m engine.main
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import yaml

from engine.ack import build_ack
from engine.mllp import start_listener
from engine.parser import (
    HL7ParseError,
    HL7ValidationError,
    parse_and_validate,
    parse_message,
)

CONFIG_PATH = Path(__file__).resolve().parent.parent / "routes.yaml"
log = logging.getLogger("engine")


def handle_message(raw: str) -> str:
    """Process one inbound message and return the ACK to send back.

    For now: parse, validate, acknowledge. Routing and transforms plug in
    here at Checkpoint 3.
    """
    try:
        msg = parse_and_validate(raw)
    except HL7ValidationError as exc:
        # Readable HL7 that breaks our rules: AE, echoing its control ID.
        log.warning("Rejected (AE): %s", exc)
        return build_ack("AE", parse_message(raw), reason=str(exc))
    except HL7ParseError as exc:
        # Not readable HL7 at all: AR, with no control ID to echo.
        log.warning("Rejected (AR): %s", exc)
        return build_ack("AR", None, reason=str(exc))

    log.info("Accepted %s %s", msg.message_type, msg.control_id)
    return build_ack("AA", msg)


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


async def run() -> None:
    config = load_config()
    inbound = config["inbound"]
    server = await start_listener(handle_message, inbound["host"], inbound["port"])
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("Engine stopped")
