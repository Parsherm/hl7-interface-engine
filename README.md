# HL7 Interface Engine

A small, Cloverleaf-style healthcare integration engine written in Python. It receives
HL7v2 messages over MLLP/TCP, validates and acknowledges them, routes them by message
type, transforms them into FHIR R4 resources, and delivers them to file and REST
destinations, with a monitoring dashboard for troubleshooting.

![Dashboard showing a down REST destination, the error queue and an HL7 message beside its FHIR output](docs/screenshot.png)

> Work in progress. All sample data is fictional; no real patient information is used.

## Status

- [x] HL7v2 parser and validation (`engine/parser.py`)
- [x] MLLP listener with ACK/NACK (`engine/mllp.py`, `engine/ack.py`)
- [x] Routing and FHIR transforms (`engine/router.py`, `engine/transforms/`)
- [x] Outbound delivery with retries, message store and error queue (`engine/outbound.py`, `engine/store.py`)
- [x] Monitoring dashboard (`engine/dashboard/`)
- [ ] Docker

## Try it

```bash
python tools/mock_receiver.py         # terminal 1: stand-in FHIR server on port 8081
python -m engine.main                 # terminal 2: start the engine on port 2575
python tools/send_messages.py         # terminal 3: send the sample messages
```

Open the dashboard at http://localhost:8080. FHIR output also appears in `fhir_out/`
and at http://localhost:8081/fhir.

## Run the tests

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest
```
