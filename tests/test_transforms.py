"""One check per row of the HL7 -> FHIR mapping tables in the interface spec."""

import pytest

from engine.parser import parse_message
from engine.transforms import TRANSFORMS, TransformError
from engine.transforms.common import fhir_id, hl7_date, hl7_datetime
from tests.conftest import load


@pytest.fixture
def patient():
    return TRANSFORMS["adt_to_patient"](parse_message(load("ADT_A01.hl7")))[0]


@pytest.fixture
def observations():
    return TRANSFORMS["oru_to_observation"](parse_message(load("ORU_R01.hl7")))


# --- ADT -> Patient ----------------------------------------------------------

def test_patient_identifier(patient):
    assert patient["resourceType"] == "Patient"
    assert patient["id"] == "mrn-100001"     # not all digits: FHIR servers refuse those
    assert patient["identifier"][0]["value"] == "100001"
    assert patient["identifier"][0]["type"]["coding"][0]["code"] == "MR"


def test_patient_name(patient):
    assert patient["name"][0] == {"family": "DOE", "given": ["JANE", "A"]}


def test_patient_birth_date_and_gender(patient):
    assert patient["birthDate"] == "1985-04-12"
    assert patient["gender"] == "female"


def test_patient_address_and_phone(patient):
    assert patient["address"][0] == {
        "line": ["123 MAIN ST"], "city": "COLUMBUS", "state": "OH", "postalCode": "43215"}
    assert patient["telecom"][0] == {"system": "phone", "value": "(614)555-0101"}


def test_patient_omits_empty_fields():
    msg = parse_message("MSH|^~\\&|A|B|C|D|20260101||ADT^A01|X1|P|2.5.1\rPID|1||5^^^DEMO||ROE^RAY")
    patient = TRANSFORMS["adt_to_patient"](msg)[0]
    for key in ("address", "telecom", "birthDate"):
        assert key not in patient
    assert patient["gender"] == "unknown"


# --- ORU -> Observation --------------------------------------------------------

def test_one_observation_per_obx(observations):
    assert [o["id"] for o in observations] == ["MSG00003-1", "MSG00003-2"]


def test_observation_code_and_subject(observations):
    obs = observations[0]
    assert obs["code"]["coding"][0] == {
        "system": "http://loinc.org", "code": "2345-7", "display": "Glucose"}
    assert obs["subject"] == {"reference": "Patient/mrn-100001"}


def test_observation_value_units_range_status(observations):
    glucose, creatinine = observations
    assert glucose["valueQuantity"]["value"] == 95
    assert glucose["valueQuantity"]["unit"] == "mg/dL"
    assert creatinine["valueQuantity"]["value"] == 1.1
    assert glucose["referenceRange"][0]["text"] == "70-99"
    assert glucose["status"] == "final"


def test_observation_time(observations):
    assert observations[0]["effectiveDateTime"].startswith("2026-11-27T09:45:00")


def test_text_result_uses_value_string():
    raw = load("ORU_R01.hl7").replace("OBX|1|NM|2345-7^Glucose^LN||95", "OBX|1|ST|2345-7^Glucose^LN||See note")
    obs = TRANSFORMS["oru_to_observation"](parse_message(raw))[0]
    assert obs["valueString"] == "See note" and "valueQuantity" not in obs


def test_non_numeric_nm_value_is_an_error():
    raw = load("ORU_R01.hl7").replace("||95|", "||high|")
    with pytest.raises(TransformError):
        TRANSFORMS["oru_to_observation"](parse_message(raw))


# --- date helpers ------------------------------------------------------------

def test_date_helpers():
    assert hl7_date("19850412") == "1985-04-12"
    assert hl7_date("") is None
    assert hl7_datetime("20261127") == "2026-11-27"
    with pytest.raises(TransformError):
        hl7_date("19851399")


def test_fhir_id_is_always_valid():
    assert fhir_id("mrn", "100001") == "mrn-100001"
    assert fhir_id("mrn", "A 12_34/5") == "mrn-A-12-34-5"      # only letters, digits, - and .
    assert len(fhir_id("x" * 100)) == 64                       # FHIR's length limit
    with pytest.raises(TransformError):
        fhir_id("", "")


def test_resources_have_narrative(patient, observations):
    assert patient["text"]["status"] == "generated"
    assert patient["text"]["div"] == ('<div xmlns="http://www.w3.org/1999/xhtml">'
                                      'DOE, JANE A; female; born 1985-04-12; MRN 100001</div>')
    assert "Glucose: 95 mg/dL (reference range 70-99), final" in observations[0]["text"]["div"]


def test_narrative_escapes_html():
    msg = parse_message("MSH|^~\\&|A|B|C|D|20260101||ADT^A01|X1|P|2.5.1\rPID|1||5^^^DEMO||O<B>RIEN^PAT")
    div = TRANSFORMS["adt_to_patient"](msg)[0]["text"]["div"]
    assert "O&lt;B&gt;RIEN" in div and "<B>" not in div
