"""HL7 -> FHIR transforms, looked up by the name used in routes.yaml."""

from engine.transforms.adt_to_patient import adt_to_patient
from engine.transforms.common import TransformError
from engine.transforms.oru_to_observation import oru_to_observation

TRANSFORMS = {
    "adt_to_patient": adt_to_patient,
    "oru_to_observation": oru_to_observation,
}

__all__ = ["TRANSFORMS", "TransformError"]
