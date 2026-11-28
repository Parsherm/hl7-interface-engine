"""Load test: how many messages per second can the engine take?

Sends N unique messages (alternating admissions and lab results) over C
concurrent MLLP connections. Each connection works like a real sender: send
one message, wait for its ACK, send the next. Then it measures two things:

  ingest    messages ACKed per second, and how long each ACK took
  delivery  time until the background worker has delivered every message
            (read from the dashboard API)

Usage (engine and mock receiver running):
    python tools/benchmark.py                      # 2,000 messages, 4 connections
    python tools/benchmark.py -n 10000 -c 8
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.mllp import MLLPBuffer, frame       # noqa: E402
from engine.parser import parse_message        # noqa: E402


def make_messages(count: int, run_id: str) -> list[str]:
    """Unique copies of the samples: new control IDs and MRNs, so none are duplicates."""
    adt = (ROOT / "samples" / "ADT_A01.hl7").read_text(encoding="utf-8")
    oru = (ROOT / "samples" / "ORU_R01.hl7").read_text(encoding="utf-8")
    messages = []
    for i in range(count):
        template, old_id = (adt, "MSG00001") if i % 2 == 0 else (oru, "MSG00003")
        text = template.replace(old_id, f"B{run_id}-{i}").replace("100001", str(2000000 + i // 2))
        messages.append(text.replace("\n", "\r").strip())
    return messages


async def sender(messages: list[str], host: str, port: int,
                 latencies: list[float], codes: dict) -> None:
    """One connection: send a message, wait for its ACK, repeat."""
    reader, writer = await asyncio.open_connection(host, port)
    buffer = MLLPBuffer()
    for text in messages:
        start = time.perf_counter()
        writer.write(frame(text))
        await writer.drain()
        acks = []
        while not acks:
            data = await reader.read(4096)
            if not data:
                raise ConnectionError("Engine closed the connection")
            acks = buffer.feed(data)
        latencies.append(time.perf_counter() - start)
        code = parse_message(acks[0]).get("MSA-1")
        codes[code] = codes.get(code, 0) + 1
    writer.close()
    await writer.wait_closed()


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(p / 100 * len(ordered)))]


async def run(count: int, connections: int, host: str, port: int, dashboard: str) -> None:
    run_id = time.strftime("%H%M%S")
    messages = make_messages(count, run_id)
    api = httpx.Client(base_url=dashboard, timeout=10)
    before = api.get("/api/stats").json()["counts"]

    latencies: list[float] = []
    codes: dict[str, int] = {}
    chunks = [messages[i::connections] for i in range(connections)]
    print(f"Sending {count:,} messages over {connections} connections...")
    start = time.perf_counter()
    await asyncio.gather(*(sender(c, host, port, latencies, codes) for c in chunks))
    ingest_time = time.perf_counter() - start

    # Delivery: wait until every accepted message is delivered or failed.
    accepted = codes.get("AA", 0)
    while True:
        counts = api.get("/api/stats").json()["counts"]
        done = sum(counts.get(s, 0) - before.get(s, 0) for s in ("delivered", "failed"))
        if done >= accepted:
            break
        await asyncio.sleep(0.2)
    total_time = time.perf_counter() - start
    failed = counts.get("failed", 0) - before.get("failed", 0)

    ms = [v * 1000 for v in latencies]
    print(f"""
Ingest (MLLP receive -> validate -> transform -> store -> ACK)
  messages          {count:,}   ACK codes: {codes}
  time              {ingest_time:.2f} s
  throughput        {count / ingest_time:,.0f} messages/s
  ACK latency       p50 {pct(ms, 50):.1f} ms   p95 {pct(ms, 95):.1f} ms   p99 {pct(ms, 99):.1f} ms   max {max(ms):.1f} ms

Delivery (background worker -> file + REST destinations)
  all delivered in  {total_time:.2f} s from the first send
  throughput        {accepted / total_time:,.0f} messages/s end to end
  failed            {failed}
  mean ACK          {statistics.mean(ms):.1f} ms""")


def main() -> None:
    parser = argparse.ArgumentParser(description="Load test the interface engine")
    parser.add_argument("-n", "--messages", type=int, default=2000)
    parser.add_argument("-c", "--connections", type=int, default=4)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2575)
    parser.add_argument("--dashboard", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    asyncio.run(run(args.messages, args.connections, args.host, args.port, args.dashboard))


if __name__ == "__main__":
    main()
