"""Tests for tools/validate_fhir.py, using a simulated FHIR server."""

import importlib.util
from pathlib import Path

import httpx

spec = importlib.util.spec_from_file_location(
    "validate_fhir", Path(__file__).resolve().parent.parent / "tools" / "validate_fhir.py")
validate_fhir = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validate_fhir)


def fake_server(issues_for):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        body = request.read().decode()
        return httpx.Response(200, json={"resourceType": "OperationOutcome",
                                         "issue": issues_for(body)})
    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_all_valid_exits_zero(capsys):
    client, seen = fake_server(lambda body: [{"severity": "information", "code": "informational"}])
    assert validate_fhir.run("http://fhir.test/fhir", False, client) == 0
    # 4 valid samples -> 3 Patients (A01, A08, test patient) + 2 Observations (ORU)
    assert len(seen) == 5
    assert all(url.endswith("/$validate") for url in seen)
    assert "All resources are valid" in capsys.readouterr().out


def test_errors_are_reported_and_exit_one(capsys):
    def issues(body):
        if '"Observation"' in body:
            return [{"severity": "error", "code": "code-invalid",
                     "expression": ["Observation.status"], "diagnostics": "Unknown code"}]
        return []
    client, _ = fake_server(issues)
    assert validate_fhir.run("http://fhir.test/fhir", False, client) == 1
    out = capsys.readouterr().out
    assert "INVALID  Observation/MSG00003-1" in out
    assert "Observation.status: Unknown code" in out


def test_unreachable_server_exits_two():
    def handler(request):
        raise httpx.ConnectError("down")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert validate_fhir.run("http://fhir.test/fhir", False, client) == 2


def test_test_patient_sample_is_included_only_if_valid():
    routes = {"ADT^A01": {"transform": "adt_to_patient"}, "ADT^A08": {"transform": "adt_to_patient"},
              "ORU^R01": {"transform": "oru_to_observation"}}
    found = validate_fhir.resources_from_samples(validate_fhir.ROOT / "samples", routes)
    ids = sorted(r["id"] for _, r in found)
    assert "mrn-100001" in ids and "mrn-999999" in ids
