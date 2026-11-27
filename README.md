# HL7 Interface Engine

A small, Cloverleaf-style healthcare integration engine written in Python. It receives
HL7v2 messages over MLLP/TCP, validates and acknowledges them, routes them by message
type, transforms them into FHIR R4 resources, and delivers them to file and REST
destinations, with a monitoring dashboard for troubleshooting.

> Work in progress. All sample data is fictional; no real patient information is used.

## Status

- [x] HL7v2 parser and validation (`engine/parser.py`)
- [x] MLLP listener with ACK/NACK (`engine/mllp.py`, `engine/ack.py`)
- [ ] Routing and FHIR transforms
- [ ] Outbound delivery and error queue
- [ ] Monitoring dashboard
- [ ] Docker

## Try it

```bash
python -m engine.main                 # terminal 1: start the engine on port 2575
python tools/send_messages.py         # terminal 2: send the sample messages
```

## Run the tests

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest
```
