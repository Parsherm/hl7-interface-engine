"""Tests for engine.parser using the sample messages."""

from pathlib import Path

import pytest

from engine.parser import (
    HL7ParseError,
    HL7ValidationError,
    parse_and_validate,
    parse_message,
)

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def load(name: str) -> str:
    return (SAMPLES / name).read_text()


@pytest.mark.parametrize(
    "name, mtype, control_id",
    [
        ("ADT_A01.hl7", "ADT^A01", "MSG00001"),
        ("ADT_A08.hl7", "ADT^A08", "MSG00002"),
        ("ORU_R01.hl7", "ORU^R01", "MSG00003"),
    ],
)
def test_valid_samples_parse(name, mtype, control_id):
    msg = parse_and_validate(load(name))
    assert msg.message_type == mtype
    assert msg.control_id == control_id


def test_msh_numbering_is_shifted():
    msg = parse_message(load("ADT_A01.hl7"))
    assert msg.get("MSH-1") == "|"
    assert msg.get("MSH-2") == "^~\\&"
    assert msg.get("MSH-3") == "SIM_EHR"
    assert msg.get("MSH-12") == "2.5.1"


def test_component_access():
    msg = parse_message(load("ADT_A01.hl7"))
    assert msg.get("PID-3.1") == "100001"
    assert msg.get("PID-5.1") == "DOE"
    assert msg.get("PID-5.2") == "JANE"
    assert msg.get("PID-11.3") == "COLUMBUS"
    assert msg.get("PID-99") == ""  # past the end is empty, not an error


def test_repeating_obx_segments():
    msg = parse_message(load("ORU_R01.hl7"))
    obx = msg.segments_named("OBX")
    assert len(obx) == 2
    assert msg.get("OBX-3.2", segment=obx[1]) == "Creatinine"
    assert msg.get("OBX-5", segment=obx[1]) == "1.1"


def test_crlf_and_cr_line_endings():
    text = load("ADT_A01.hl7")
    for sep in ("\r", "\r\n"):
        msg = parse_message(text.replace("\n", sep))
        assert len(msg.segments) == 4


def test_escape_sequences():
    raw = "MSH|^~\\&|A|B|C|D|20260101||ADT^A01|X1|P|2.5.1\rPID|1||5^^^DEMO||SMITH\\T\\JONES^PAT"
    msg = parse_message(raw)
    assert msg.get("PID-5.1") == "SMITH&JONES"


def test_missing_mrn_is_rejected():
    with pytest.raises(HL7ValidationError, match="PID-3.1"):
        parse_and_validate(load("bad_missing_mrn.hl7"))


def test_unsupported_type_is_rejected():
    with pytest.raises(HL7ValidationError, match="SIU\\^S12"):
        parse_and_validate(load("bad_unsupported_type.hl7"))


def test_non_hl7_text_is_a_parse_error():
    with pytest.raises(HL7ParseError):
        parse_message("hello, this is not HL7")


def test_oru_without_obx_is_rejected():
    raw = load("ORU_R01.hl7").split("OBX")[0]
    with pytest.raises(HL7ValidationError, match="OBX"):
        parse_and_validate(raw)
