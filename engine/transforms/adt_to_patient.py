"""ADT^A01 / ADT^A08 -> FHIR R4 Patient.

Follows the "ADT to FHIR Patient" mapping table in the interface spec.
"""

from __future__ import annotations

from engine.parser import HL7Message
from engine.transforms.common import drop_empty, fhir_id, hl7_date, narrative

# HL7 administrative sex (table 0001) -> FHIR administrative gender
GENDER = {"M": "male", "F": "female", "O": "other", "U": "unknown"}


def adt_to_patient(msg: HL7Message) -> list[dict]:
    mrn = msg.get("PID-3.1")
    patient = {
        "resourceType": "Patient",
        "id": fhir_id("mrn", mrn),       # "mrn-100001": FHIR servers refuse all-digit ids
        "identifier": [{
            "use": "usual",
            "type": {"coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                "code": "MR",
                "display": "Medical record number",
            }]},
            "system": f"urn:demo:mrn:{msg.get('PID-3.4') or 'local'}",
            "value": mrn,
        }],
        "name": [{
            "family": msg.get("PID-5.1"),
            "given": [msg.get("PID-5.2"), msg.get("PID-5.3")],
        }],
        "gender": GENDER.get(msg.get("PID-8"), "unknown"),
        "birthDate": hl7_date(msg.get("PID-7")),
        "address": [{
            "line": [msg.get("PID-11.1"), msg.get("PID-11.2")],
            "city": msg.get("PID-11.3"),
            "state": msg.get("PID-11.4"),
            "postalCode": msg.get("PID-11.5"),
        }],
    }
    name = msg.get("PID-5.1") + ", " + " ".join(
        p for p in (msg.get("PID-5.2"), msg.get("PID-5.3")) if p)
    details = [name.strip(", "), patient["gender"]]
    if patient["birthDate"]:
        details.append(f"born {patient['birthDate']}")
    details.append(f"MRN {mrn}")
    patient["text"] = narrative("; ".join(details))

    phone = msg.get("PID-13")
    if phone:   # a phone entry without a number is invalid FHIR
        patient["telecom"] = [{"system": "phone", "value": phone}]
    return [drop_empty(patient)]
