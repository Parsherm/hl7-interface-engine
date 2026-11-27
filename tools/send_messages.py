"""Send sample HL7 messages to the engine and print each ACK.

Usage (engine must be running):
    python tools/send_messages.py                    # every file in samples/
    python tools/send_messages.py samples/ADT_A01.hl7
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.mllp import send_message          # noqa: E402
from engine.parser import parse_message       # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2575)
    args = parser.parse_args()

    files = args.files or sorted((ROOT / "samples").glob("*.hl7"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        ack = parse_message(send_message(text, args.host, args.port))
        code, acked_id, reason = ack.get("MSA-1"), ack.get("MSA-2"), ack.get("MSA-3")
        line = f"{path.name:28} -> {code}  (acks {acked_id or 'n/a'})"
        print(line + (f"  {reason}" if reason else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
