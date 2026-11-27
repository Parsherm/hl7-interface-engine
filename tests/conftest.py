"""Shared test fixtures."""

from pathlib import Path

import pytest

from engine.engine import InterfaceEngine
from engine.outbound import DeliveryError
from engine.store import MessageStore

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def load(name: str) -> str:
    return (SAMPLES / name).read_text()


class FakeDestination:
    """Records what it receives; can be switched to fail like a downed server."""

    def __init__(self, name):
        self.name = name
        self.received = []
        self.down = False

    def send(self, resources):
        if self.down:
            raise DeliveryError("Connection refused")
        self.received.extend(resources)


TEST_CONFIG = {
    "outbound": {},
    "routes": {
        "ADT^A01": {"transform": "adt_to_patient", "destinations": ["files", "ehr"]},
        "ADT^A08": {"transform": "adt_to_patient", "destinations": ["files", "ehr"]},
        "ORU^R01": {"transform": "oru_to_observation", "destinations": ["files", "lab"]},
    },
    "delivery": {"retry_delays": [0, 0, 0]},   # retry instantly in tests
}


@pytest.fixture
def dests():
    return {n: FakeDestination(n) for n in ("files", "ehr", "lab")}


@pytest.fixture
def engine(dests):
    return InterfaceEngine(TEST_CONFIG, store=MessageStore(), destinations=dests)
