"""Tests for the dashboard's JSON API."""

import pytest
from fastapi.testclient import TestClient

from engine.dashboard.app import create_app
from tests.conftest import TEST_CONFIG, load


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine, TEST_CONFIG))


def test_page_loads(client):
    resp = client.get("/")
    assert resp.status_code == 200 and "Thread monitor" in resp.text


def test_stats_show_thread_state(engine, dests, client):
    assert {t["state"] for t in client.get("/api/stats").json()["outbound"]} == {"idle"}
    dests["ehr"].down = True
    engine.handle_message(load("ADT_A01.hl7"))
    engine.deliver(1)
    outbound = {t["name"]: t for t in client.get("/api/stats").json()["outbound"]}
    assert outbound["files"]["state"] == "up"
    assert outbound["ehr"]["state"] == "down"
    assert "Connection refused" in outbound["ehr"]["last_error"]


def test_message_log_and_detail(engine, client):
    engine.handle_message(load("ORU_R01.hl7"))
    rows = client.get("/api/messages").json()
    assert rows[0]["message_type"] == "ORU^R01"
    detail = client.get(f"/api/messages/{rows[0]['id']}").json()
    assert [s["name"] for s in detail["segments"]] == ["MSH", "PID", "OBR", "OBX", "OBX"]
    pid = detail["segments"][1]["fields"]
    assert {"n": 5, "value": "DOE^JANE^A"} in pid
    assert len(detail["fhir"]) == 2


def test_error_queue_and_resend(engine, dests, client):
    engine.handle_message(load("bad_missing_mrn.hl7"))
    dests["lab"].down = True
    engine.handle_message(load("ORU_R01.hl7"))
    engine.deliver(2)
    assert [e["status"] for e in client.get("/api/errors").json()] == ["failed", "rejected"]

    assert client.post("/api/messages/1/resend").status_code == 409   # rejected: nothing to resend
    dests["lab"].down = False
    assert client.post("/api/messages/2/resend").json() == {"id": 2, "status": "delivered"}
    assert [e["status"] for e in client.get("/api/errors").json()] == ["rejected"]


def test_unknown_message_is_404(client):
    assert client.get("/api/messages/999").status_code == 404
