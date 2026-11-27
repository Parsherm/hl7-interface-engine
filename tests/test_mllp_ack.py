"""Tests for MLLP framing, ACK building, and the listener end to end."""

import asyncio
from pathlib import Path

from engine.ack import build_ack
from engine.main import handle_message
from engine.mllp import END_BLOCK, START_BLOCK, MLLPBuffer, frame, start_listener
from engine.parser import parse_message

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def load(name):
    return (SAMPLES / name).read_text()


# --- MLLP framing ---------------------------------------------------------

def test_frame_wraps_message():
    assert frame("MSH|x") == START_BLOCK + b"MSH|x" + END_BLOCK


def test_buffer_two_messages_in_one_read():
    buf = MLLPBuffer()
    assert buf.feed(frame("ONE") + frame("TWO")) == ["ONE", "TWO"]


def test_buffer_message_split_across_reads():
    buf = MLLPBuffer()
    data = frame("MSH|split message")
    assert buf.feed(data[:5]) == []
    assert buf.feed(data[5:]) == ["MSH|split message"]


def test_buffer_ignores_junk_before_start_byte():
    buf = MLLPBuffer()
    assert buf.feed(b"noise" + frame("REAL")) == ["REAL"]


# --- ACK building ----------------------------------------------------------

def test_aa_ack_echoes_control_id_and_swaps_apps():
    ack = parse_message(build_ack("AA", parse_message(load("ADT_A01.hl7"))))
    assert ack.get("MSA-1") == "AA"
    assert ack.get("MSA-2") == "MSG00001"
    assert ack.get("MSH-3") == "HL7_ENGINE"     # we are now the sender
    assert ack.get("MSH-5") == "SIM_EHR"        # original sender receives it
    assert ack.message_type == "ACK^A01"


def test_reason_with_delimiters_is_escaped():
    ack_text = build_ack("AE", parse_message(load("ADT_A01.hl7")), reason="bad | value ^ here")
    assert parse_message(ack_text).get("MSA-3") == "bad | value ^ here"


def test_handle_message_codes():
    def code(text):
        return parse_message(handle_message(text)).get("MSA-1")
    assert code(load("ADT_A01.hl7")) == "AA"
    assert code(load("bad_missing_mrn.hl7")) == "AE"
    assert code("garbage that is not HL7") == "AR"


# --- End to end over a real TCP socket --------------------------------------

def test_listener_end_to_end():
    async def scenario():
        server = await start_listener(handle_message, "127.0.0.1", 0)  # port 0 = any free port
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        results = []
        for name in ("ADT_A01.hl7", "ORU_R01.hl7", "bad_unsupported_type.hl7"):
            writer.write(frame(load(name)))        # several messages, one connection
            await writer.drain()
            buf = MLLPBuffer()
            acks = []
            while not acks:
                acks = buf.feed(await reader.read(4096))
            ack = parse_message(acks[0])
            results.append((ack.get("MSA-1"), ack.get("MSA-2")))
        writer.close()
        server.close()
        await server.wait_closed()
        return results

    assert asyncio.run(scenario()) == [
        ("AA", "MSG00001"),
        ("AA", "MSG00003"),
        ("AE", "MSG00005"),
    ]
