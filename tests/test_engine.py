"""Routing, store-and-forward delivery, the error queue and resend."""

import json

import httpx

from engine.outbound import FileDestination, RestDestination, send_with_retries
from engine.parser import parse_message
from tests.conftest import load


def ack_code(ack):
    return parse_message(ack).get("MSA-1")


def test_adt_and_oru_are_routed_to_their_destinations(engine, dests):
    engine.start()
    assert ack_code(engine.handle_message(load("ADT_A01.hl7"))) == "AA"
    assert ack_code(engine.handle_message(load("ORU_R01.hl7"))) == "AA"
    engine.wait_until_idle()
    engine.stop()

    assert [r["resourceType"] for r in dests["ehr"].received] == ["Patient"]
    assert [r["resourceType"] for r in dests["lab"].received] == ["Observation"] * 2
    assert len(dests["files"].received) == 3
    assert engine.store.status_counts() == {"delivered": 2}


def test_rejected_messages_land_in_error_queue(engine):
    assert ack_code(engine.handle_message(load("bad_missing_mrn.hl7"))) == "AE"
    assert ack_code(engine.handle_message("not hl7")) == "AR"
    queue = engine.store.error_queue()
    assert [m["status"] for m in queue] == ["rejected", "rejected"]
    assert "PID-3.1" in queue[1]["reason"]


def test_downed_destination_fails_then_resend_succeeds(engine, dests):
    dests["ehr"].down = True
    engine.handle_message(load("ADT_A01.hl7"))
    assert engine.deliver(1) == "failed"

    msg = engine.store.get_message(1)
    by_dest = {d["destination"]: d for d in msg["deliveries"]}
    assert by_dest["files"]["status"] == "delivered"      # one destination down
    assert by_dest["ehr"]["status"] == "failed"           # does not block the other
    assert by_dest["ehr"]["attempts"] == 4                # 1 try + 3 retries
    assert "Connection refused" in msg["reason"]
    assert engine.store.error_queue()[0]["id"] == 1

    dests["ehr"].down = False                             # the server comes back
    assert engine.resend(1) == "delivered"
    assert len(dests["files"].received) == 1              # files not sent twice
    assert dests["ehr"].received[0]["id"] == "mrn-100001"
    assert engine.store.error_queue() == []


def test_duplicate_control_id_is_acked_but_not_delivered(engine, dests):
    engine.handle_message(load("ADT_A01.hl7"))
    assert ack_code(engine.handle_message(load("ADT_A01.hl7"))) == "AA"
    assert engine.store.status_counts() == {"queued": 1, "duplicate": 1}


def test_retry_counts():
    class Flaky:
        name = "flaky"
        calls = 0

        def send(self, resources):
            from engine.outbound import DeliveryError
            self.calls += 1
            if self.calls < 3:
                raise DeliveryError("timeout")

    assert send_with_retries(Flaky(), [], [0, 0, 0]) == (True, 3, "")


def test_file_destination_writes_json(tmp_path):
    FileDestination("files", tmp_path).send([{"resourceType": "Patient", "id": "7"}])
    assert json.loads((tmp_path / "Patient" / "7.json").read_text())["id"] == "7"


def test_rest_destination_puts_each_resource():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url)))
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    RestDestination("api", "http://fhir.test/fhir", client=client).send(
        [{"resourceType": "Patient", "id": "100001"}])
    assert seen == [("PUT", "http://fhir.test/fhir/Patient/100001")]


def test_rejected_by_server_is_not_retried_and_explains_why():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json={"resourceType": "OperationOutcome", "issue": [
            {"severity": "error", "code": "processing",
             "diagnostics": "Patient.gender: invalid code 'F'"}]})

    dest = RestDestination("api", "http://fhir.test/fhir",
                           client=httpx.Client(transport=httpx.MockTransport(handler)))
    ok, attempts, error = send_with_retries(dest, [{"resourceType": "Patient", "id": "p1"}], [0, 0, 0])
    assert (ok, attempts) == (False, 1)            # 4xx: one try, no pointless retries
    assert "invalid code 'F'" in error             # the server's own explanation is kept


def test_server_error_is_retried():
    responses = iter([httpx.Response(503), httpx.Response(200)])
    dest = RestDestination("api", "http://fhir.test/fhir",
                           client=httpx.Client(transport=httpx.MockTransport(lambda r: next(responses))))
    assert send_with_retries(dest, [{"resourceType": "Patient", "id": "p1"}], [0, 0, 0]) == (True, 2, "")


def test_queued_messages_are_recovered_after_restart(tmp_path, dests):
    from engine.engine import InterfaceEngine
    from engine.store import MessageStore
    from tests.conftest import TEST_CONFIG

    db = tmp_path / "engine.db"
    first = InterfaceEngine(TEST_CONFIG, store=MessageStore(db), destinations=dests)
    first.handle_message(load("ADT_A01.hl7"))        # ACKed, but the worker never ran:
    first.handle_message(load("ORU_R01.hl7"))        # the engine "crashed" here
    assert dests["ehr"].received == []

    second = InterfaceEngine(TEST_CONFIG, store=MessageStore(db), destinations=dests)
    second.start()
    second.wait_until_idle()
    second.stop()
    assert second.store.status_counts() == {"delivered": 2}
    assert dests["ehr"].received[0]["resourceType"] == "Patient"     # order kept
    assert len(dests["lab"].received) == 2
