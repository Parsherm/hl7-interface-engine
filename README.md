# HL7 Interface Engine

[![tests](https://github.com/Parsherm/hl7-interface-engine/actions/workflows/tests.yml/badge.svg)](https://github.com/Parsherm/hl7-interface-engine/actions/workflows/tests.yml)

A small, Cloverleaf-style healthcare integration engine written in Python. It receives
HL7v2 messages over MLLP/TCP, validates and acknowledges them, runs Tcl inbound filters,
routes them by message type, transforms them into FHIR R4 resources, and delivers them to
file and REST destinations with retries, an error queue and a monitoring dashboard.

![Dashboard showing a down REST destination, the error queue and an HL7 message beside its FHIR output](docs/screenshot.png)

> All sample data is fictional. No real patient information is used anywhere in this project.

## What it does

- **Inbound thread:** an asyncio TCP server on port 2575 that speaks MLLP, handles several messages per connection and partial reads, and replies to every message with an HL7 ACK (AA, AE or AR).
- **Validation:** a hand-written HL7v2 parser (segments, fields, components, repetitions, escape sequences) and interface rules for required fields and supported message types.
- **Tcl filters:** inbound procs in the style of Cloverleaf TPS that return `CONTINUE` or `KILL`; the included filter drops test-patient registrations.
- **Routing:** `routes.yaml` maps each message type to a transform and a set of outbound threads, checked at startup.
- **Transforms:** ADT^A01/A08 to FHIR `Patient`; ORU^R01 to one FHIR `Observation` per OBX.
- **Store and forward:** every message is saved to SQLite before it is acknowledged; a background worker delivers it, so a slow or broken destination never blocks the sender.
- **Outbound threads:** a file writer and a FHIR REST client (`PUT`, so resends are safe), each retried with backoff (1, 2, 4 s).
- **Error queue and resend:** rejected and failed messages are kept with their reason; resend retries only the destinations that failed.
- **Spec validation:** every resource the engine produces validates against the FHIR R4 specification on the public HAPI reference server, with 0 errors (`tools/validate_fhir.py`).
- **Monitoring dashboard:** live thread status, message log, HL7 beside FHIR with field addresses on hover (`PID-5`), and one-click resend.

## Architecture

```mermaid
flowchart LR
    S[Source system] -- "HL7v2 over MLLP/TCP" --> I[Inbound thread :2575]
    I -- "ACK / NACK" --> S
    I --> P[Parse + validate]
    P --> F[Tcl filter]
    F --> R[Router<br/>routes.yaml]
    R --> X[Transform<br/>HL7 to FHIR]
    X --> DB[(Message store<br/>SQLite)]
    DB --> W[Delivery worker<br/>retries 1, 2, 4 s]
    W --> FO[fhir_files]
    W --> API[FHIR REST APIs]
    P -- "rejected" --> DB
    W -- "failed" --> DB
    DB --- UI[Dashboard :8080]
```

Each part maps to an interface-engine concept: the listener is an inbound thread, `routes.yaml`
holds the routes, transforms are the Xlates, the Tcl filter is a TPS proc, and the file and REST
destinations are outbound threads.

## Quick start (Docker)

```bash
docker compose up --build
docker compose exec engine python tools/send_messages.py
```

Then open the dashboard at http://localhost:8080. The mock FHIR server is at
http://localhost:8081/fhir. To simulate an outage, run `docker compose stop mock-receiver`,
send a message, watch the thread turn red, then `docker compose start mock-receiver` and click
**Resend failed deliveries**.

## Run without Docker

Requires Python 3.10+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

python tools/mock_receiver.py         # terminal 1: mock FHIR server on port 8081
python -m engine.main                 # terminal 2: engine on 2575, dashboard on 8080
python tools/send_messages.py         # terminal 3: send the sample messages
```

The Tcl filter uses Python's built-in Tcl (`tkinter`, included with the standard Windows and
macOS installers) or, if that is missing, the `tclsh` command.

## Interface spec

### Supported messages

| Message | Trigger | Transform | Outbound threads |
| --- | --- | --- | --- |
| ADT^A01 | Patient admitted | Patient | `fhir_files`, `mock_ehr_api` |
| ADT^A08 | Patient information updated | Patient | `fhir_files`, `mock_ehr_api` |
| ORU^R01 | Lab result | Observation (one per OBX) | `fhir_files`, `mock_lab_api` |
| Anything else | | | AE, error queue |

### ADT to FHIR Patient

| HL7 | Meaning | FHIR Patient | Rule |
| --- | --- | --- | --- |
| PID-3.1 | MRN | `id` as `mrn-<MRN>`, `identifier[0].value` | Required |
| PID-5.1 / PID-5.2 / PID-5.3 | Last / first / middle name | `name[0].family` / `given` | Last name required |
| PID-7 | Date of birth | `birthDate` | YYYYMMDD to YYYY-MM-DD |
| PID-8 | Sex | `gender` | M male, F female, O other, else unknown |
| PID-11 | Address | `address[0]` | Street lines, city, state, ZIP |
| PID-13 | Phone | `telecom[0]` | Only when present |

### ORU to FHIR Observation

| HL7 | Meaning | FHIR Observation | Rule |
| --- | --- | --- | --- |
| PID-3.1 | MRN | `subject.reference` | `Patient/mrn-<MRN>` |
| OBX-3 | Test code and name | `code.coding[0]` | LN maps to `http://loinc.org` |
| OBX-5 | Result | `valueQuantity.value` or `valueString` | Number when OBX-2 is NM; non-numeric NM is rejected |
| OBX-6 | Units | `valueQuantity.unit` | |
| OBX-7 | Reference range | `referenceRange[0].text` | |
| OBX-11 | Result status | `status` | F final, P preliminary, C corrected, X cancelled |
| OBX-14 (or OBR-7) | Observation time | `effectiveDateTime` | Engine's local time zone when none given |

### Acknowledgments and errors

| Situation | ACK | Result |
| --- | --- | --- |
| Valid, routed and queued | AA | Delivered in the background |
| Not HL7 (no MSH) | AR | Stored as `rejected` |
| Fails a rule, unsupported type, or cannot be transformed | AE, reason in MSA-3 | Stored as `rejected` |
| Test patient (Tcl filter returns KILL) | AA | Stored as `filtered`, not delivered |
| Same sender and control ID seen before | AA | Stored as `duplicate`, not delivered |
| Destination down after 4 attempts | (already AA) | `failed`; resend from the dashboard |
| Destination rejects the data (HTTP 4xx) | (already AA) | `failed` after 1 attempt, with the server's explanation |

## Design decisions

- **ACK after storing, not after delivering.** AA means "the engine has your message safely". Delivery happens afterwards, so one slow destination cannot hold up the sender or the other destinations.
- **Transform before the ACK.** Data problems (a bad date, a non-numeric result) are caught while the sender is still connected and come back as AE, where they can be fixed. Only temporary problems happen after the ACK, and those are retried.
- **Per-destination delivery state.** Each destination succeeds or fails on its own, and resend retries only the failed ones, so nothing is written twice.
- **FHIR `PUT` with stable IDs.** Sending the same resource twice updates one record instead of creating two, which makes resends and duplicates harmless.
- **Retry only what retrying can fix.** Connection failures and server errors (5xx) are retried with backoff. A 4xx response means the server understood the data and refused it, so the engine stops after one attempt and records the server's explanation from its OperationOutcome.
- **Resource ids built for real servers.** Patient ids are `mrn-<MRN>`, not the bare MRN: FHIR ids allow only letters, digits, `-` and `.`, and servers such as HAPI refuse client-assigned ids made only of digits. Validating against a real server is what surfaced this.
- **Durability over speed by default.** The store waits for the disk on every commit, because an ACK promises the message is safe. The faster mode is a documented opt-in.
- **Configuration over code.** Routes, destinations, retries and filters live in `routes.yaml`; the router rejects typos at startup.
- **A hand-written parser.** Writing the HL7 parser (instead of importing one) made the format's details explicit, such as MSH numbering being shifted by one because MSH-1 is the field separator itself.

## Project layout

```
engine/
  main.py              starts the listener, delivery worker and dashboard
  engine.py            the pipeline: receive, validate, filter, route, transform, store, deliver
  mllp.py              MLLP framing and the asyncio TCP listener
  parser.py            HL7v2 parser and validation rules
  ack.py               ACK builder (AA / AE / AR)
  filters.py           runs Tcl filter procs (tkinter or tclsh)
  router.py            routes from routes.yaml
  transforms/          HL7 to FHIR mappings
  outbound.py          file and REST destinations, retries
  store.py             SQLite message store and error queue
  dashboard/           monitoring web app
filters/               Tcl filter procs
samples/               fictional HL7 messages, valid and invalid
tools/                 message sender, mock FHIR server, FHIR validator, load test
examples/              configuration that also delivers to a real FHIR server
tests/                 parser, MLLP, ACKs, transforms, delivery, filters, dashboard
docker/                configuration used by Docker Compose
```

## Validating against the FHIR specification

```bash
python tools/validate_fhir.py              # uses the public HAPI R4 test server
python tools/validate_fhir.py --warnings   # also list warnings
```

The tool transforms every valid sample the way the engine does and sends each resource to the
server's `$validate` operation, which checks it against the FHIR R4 specification and returns any
problems. To deliver to a real FHIR server as well as the mock, start the engine with the example
configuration:

```bash
HL7_ENGINE_CONFIG=examples/routes.hapi.yaml python -m engine.main          # macOS/Linux
$env:HL7_ENGINE_CONFIG="examples/routes.hapi.yaml"; python -m engine.main  # Windows PowerShell
```

Only fictional sample data is ever sent to the public test server.

**Result (HAPI FHIR R4 test server, November 2026):** all 5 resources valid, 0 errors. Patients have
no warnings. Each Observation has two expected warnings: the public server does not load the LOINC
code system, so it cannot confirm the test codes, and the sample messages carry no performer.

Validation also caught two real issues that the mock server had accepted:

- **All-digit ids.** HAPI refuses client-assigned ids made only of digits, so `Patient/100001`
  became `Patient/mrn-100001`.
- **Unresolved references.** An Observation for a patient the server had never seen failed with
  "Unable to resolve resource". Delivering the ADT before the ORU fixed it, which is why
  registration feeds must reach a system before results for that patient.

## Performance

```bash
python tools/benchmark.py -n 2000 -c 4     # engine and mock receiver must be running
```

The load test sends 2,000 unique messages (alternating ADT^A01 and ORU^R01) over 4 concurrent MLLP
connections, each waiting for its ACK before sending the next, as real senders do. Measured on a
Windows desktop with the engine and mock receiver on the same machine and `durability: full`:

| Measure | Result |
| --- | --- |
| Ingest (receive, validate, filter, transform, store, ACK) | **605 messages/s** |
| ACK latency | p50 6.3 ms, p95 9.6 ms, p99 11.4 ms |
| End-to-end delivery (file + REST, every message) | 94 messages/s |
| Messages lost or failed | 0 |

ACKs stay fast while delivery runs behind, which is the point of store and forward: senders never
wait on slow destinations.

### What the load test found

The first run managed 51 messages/s with 78 ms ACKs. Timing each step showed parsing and
transforming took 0.08 ms per message, while saving to SQLite took 10.5 ms: almost all of it
waiting for the disk to confirm each write (fsync). The fixes, all keeping full durability:

- **One transaction per message** instead of two on intake and three on delivery, so fewer disk syncs. A message can no longer exist without its delivery rows.
- **WAL journal mode**, which appends changes to a log instead of rewriting the database.
- **Indexes** on the duplicate check and the error queue. The duplicate check had been scanning every message ever received, so it would have slowed the engine down a little more every day.

On the same machine (a Linux VM), ingest went from 51 to 223 messages/s and end-to-end delivery
from 24 to 174 messages/s.

`durability: normal` in `routes.yaml` is far faster, but a power cut could then lose messages that
were already ACKed, so it is off by default.

The load test also exposed a bug: messages that were ACKed but still queued when the engine
stopped were never delivered. The engine now re-queues them on startup, oldest first, and a test
kills the engine mid-load to prove nothing is lost. Combined with idempotent `PUT`, delivery is
at-least-once: nothing is lost, and a rare repeat after a crash is harmless.

### Next step for scale

Delivery runs in one worker that serves every destination in turn. Giving each outbound thread its
own worker and queue, as Cloverleaf does, would let destinations deliver in parallel while each
keeps its own message order.

## Tests

```bash
pytest
```

Tests cover each row of the mapping tables, MLLP framing edge cases (split and combined reads), a
real TCP round trip, retries, the error queue, resend, duplicates, the Tcl filter and the
dashboard API. GitHub Actions runs them on every push.

## Roadmap

- More message types (ADT^A03 discharge, SIU scheduling) and HL7 repetitions beyond the first
- TLS for MLLP and authentication for the dashboard
- Configurable ACK timing (accept on receipt vs. after delivery)
- One worker per outbound thread, so destinations deliver in parallel
- Message search by patient MRN and date range
- Map the responsible observer (OBX-16) to `Observation.performer`
