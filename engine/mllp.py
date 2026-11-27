"""MLLP (Minimal Lower Layer Protocol): how HL7v2 travels over TCP.

TCP delivers a continuous stream of bytes. It does not know where one message
ends and the next begins: one read might return half a message, or two and a
half. MLLP solves this by wrapping every message in marker bytes:

    <VT> message text <FS><CR>
    0x0B               0x1C 0x0D

The receiver collects bytes until it sees the end markers, and only then
treats what is between them as one complete message.
"""

from __future__ import annotations

import asyncio
import logging
import socket
from typing import Callable

START_BLOCK = b"\x0b"          # VT, "vertical tab"
END_BLOCK = b"\x1c\x0d"        # FS + CR, "file separator" + carriage return
ENCODING = "utf-8"

log = logging.getLogger(__name__)


def frame(message: str) -> bytes:
    """Wrap an HL7 message in MLLP start/end bytes, ready to send."""
    return START_BLOCK + message.encode(ENCODING) + END_BLOCK


class MLLPBuffer:
    """Collects incoming bytes and hands back complete messages.

    Feed it whatever TCP gives you; it returns every message that is now
    complete and keeps any partial message for the next feed.
    """

    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, data: bytes) -> list[str]:
        self._buffer += data
        messages: list[str] = []
        while True:
            start = self._buffer.find(START_BLOCK)
            if start == -1:
                self._buffer = b""          # no start byte: nothing useful yet
                break
            end = self._buffer.find(END_BLOCK, start)
            if end == -1:
                self._buffer = self._buffer[start:]   # keep the partial message
                break
            body = self._buffer[start + 1:end]
            messages.append(body.decode(ENCODING, errors="replace"))
            self._buffer = self._buffer[end + len(END_BLOCK):]
        return messages


# A handler takes the message text and returns the ACK text to send back.
Handler = Callable[[str], str]


async def _serve_connection(reader: asyncio.StreamReader,
                            writer: asyncio.StreamWriter,
                            handler: Handler) -> None:
    """Handle one connected sender until it disconnects."""
    peer = writer.get_extra_info("peername")
    log.info("Connection opened from %s", peer)
    buffer = MLLPBuffer()
    try:
        while True:
            data = await reader.read(4096)
            if not data:                     # empty read = sender closed
                break
            for message in buffer.feed(data):
                ack = handler(message)
                writer.write(frame(ack))
                await writer.drain()
    except ConnectionError as exc:
        log.warning("Connection from %s dropped: %s", peer, exc)
    finally:
        writer.close()
        log.info("Connection closed from %s", peer)


async def start_listener(handler: Handler, host: str, port: int) -> asyncio.base_events.Server:
    """Start the inbound thread: a TCP server that speaks MLLP."""
    server = await asyncio.start_server(
        lambda r, w: _serve_connection(r, w, handler), host, port
    )
    for sock in server.sockets:
        log.info("MLLP listener on %s", sock.getsockname())
    return server


def send_message(message: str, host: str, port: int, timeout: float = 10.0) -> str:
    """Client side: send one message and wait for its ACK. Returns the ACK text."""
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(frame(message))
        buffer = MLLPBuffer()
        while True:
            data = sock.recv(4096)
            if not data:
                raise ConnectionError("Connection closed before an ACK arrived")
            acks = buffer.feed(data)
            if acks:
                return acks[0]
