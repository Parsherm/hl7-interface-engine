"""ORU^R01 -> FHIR R4 Observation (one per OBX segment).

Follows the "ORU to FHIR Observation" mapping table in the interface spec.
"""

from __future__ import annotations

from engine.parser import HL7Message
from engine.transforms.common import (
    TransformError,
    drop_empty,
    fhir_id,
    hl7_datetime,
    narrative,
)

# HL7 observation result status (table 0085) -> FHIR Observation.status
STATUS = {"F": "final", "P": "preliminary", "C": "corrected", "X": "cancelled"}

# Coding system names used in HL7 -> FHIR system URLs
CODE_SYSTEMS = {"LN": "http://loinc.org"}


def _number(text: str) -> int | float:
    try:
        number = float(text)
    except ValueError:
        raise TransformError(f"OBX-5 is not numeric: {text!r}") from None
    return int(number) if number.is_integer() and "." not in text else number


def oru_to_observation(msg: HL7Message) -> list[dict]:
    mrn = msg.get("PID-3.1")
    observations = []
    for obx in msg.segments_named("OBX"):
        def get(path: str) -> str:
            return msg.get(path, segment=obx)

        set_id = get("OBX-1") or str(len(observations) + 1)
        value_type = get("OBX-2")
        raw_value = get("OBX-5")
        units = get("OBX-6")

        obs = {
            "resourceType": "Observation",
            "id": fhir_id(msg.control_id, set_id),
            "status": STATUS.get(get("OBX-11"), "unknown"),
            "category": [{"coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                "code": "laboratory",
            }]}],
            "code": {
                "coding": [{
                    "system": CODE_SYSTEMS.get(get("OBX-3.3"), get("OBX-3.3")),
                    "code": get("OBX-3.1"),
                    "display": get("OBX-3.2"),
                }],
                "text": get("OBX-3.2"),
            },
            "subject": {"reference": f"Patient/{fhir_id('mrn', mrn)}"},
            "effectiveDateTime": hl7_datetime(get("OBX-14") or msg.get("OBR-7")),
            "referenceRange": [{"text": get("OBX-7")}],
        }
        if value_type == "NM":
            obs["valueQuantity"] = {
                "value": _number(raw_value),
                "unit": units,
                "system": "http://unitsofmeasure.org",
                "code": units,
            }
        else:
            obs["valueString"] = raw_value

        summary = f"{get('OBX-3.2') or get('OBX-3.1')}: {raw_value} {units}".strip()
        if get("OBX-7"):
            summary += f" (reference range {get('OBX-7')})"
        obs["text"] = narrative(f"{summary}, {obs['status']}")
        observations.append(drop_empty(obs))
    return observations
