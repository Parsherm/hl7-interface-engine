"""Tests for the Tcl inbound filter."""

import shutil

import pytest

from engine.engine import InterfaceEngine
from engine.filters import FilterError, TclFilter, _tkinter_available
from engine.parser import parse_message
from engine.store import MessageStore
from tests.conftest import TEST_CONFIG, load

FILTER = "filters/drop_test_patients.tcl"
BACKENDS = [b for b, ok in (("tkinter", _tkinter_available()),
                            ("tclsh", shutil.which("tclsh") is not None)) if ok]

pytestmark = pytest.mark.skipif(not BACKENDS, reason="no Tcl interpreter available")


@pytest.mark.parametrize("backend", BACKENDS)
def test_filter_dispositions(backend):
    f = TclFilter(FILTER, backend=backend)
    assert f(load("ADT_A01.hl7")) == "CONTINUE"
    assert f(load("ADT_A01_test_patient.hl7")) == "KILL"
    assert f(load("ADT_A01_test_patient.hl7").replace("\n", "\r")) == "KILL"


@pytest.mark.parametrize("backend", BACKENDS)
def test_bad_return_value_is_an_error(tmp_path, backend):
    script = tmp_path / "bad.tcl"
    script.write_text("proc filter_message {msg} { return MAYBE }")
    with pytest.raises(FilterError, match="MAYBE"):
        TclFilter(script, backend=backend)(load("ADT_A01.hl7"))


def test_missing_script_is_an_error():
    with pytest.raises(FilterError, match="not found"):
        TclFilter("filters/nope.tcl")


def test_killed_message_is_acked_but_not_delivered(dests):
    engine = InterfaceEngine(TEST_CONFIG, store=MessageStore(), destinations=dests,
                             filters=[TclFilter(FILTER)])
    ack = parse_message(engine.handle_message(load("ADT_A01_test_patient.hl7")))
    assert ack.get("MSA-1") == "AA"
    assert engine.store.status_counts() == {"filtered": 1}
    assert engine.store.recent_messages()[0]["reason"] == "Dropped by filter drop_test_patients.tcl"
    # A real patient still flows through.
    engine.handle_message(load("ADT_A01.hl7"))
    assert engine.store.status_counts() == {"filtered": 1, "queued": 1}
