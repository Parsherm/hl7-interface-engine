"""Monitoring dashboard: a small web app that runs inside the engine process.

It reads from the same message store the engine writes to, so what you see
is exactly what the engine did. The page polls the JSON API every 3 seconds.

  GET  /                          the dashboard page
  GET  /api/stats                 thread status and message counts
  GET  /api/messages              latest messages (the live log)
  GET  /api/messages/{id}         one message: raw HL7, FHIR output, deliveries
  GET  /api/errors                the error queue
  POST /api/messages/{id}/resend  retry a failed message's failed destinations
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from engine.engine import InterfaceEngine
from engine.parser import HL7ParseError, parse_message

TEMPLATE = Path(__file__).resolve().parent / "templates" / "index.html"


def split_segments(raw: str) -> list[dict]:
    """Break raw HL7 into segments and numbered fields for the detail view."""
    try:
        msg = parse_message(raw)
    except HL7ParseError:
        return [{"name": "?", "fields": [{"n": 0, "value": raw}]}]
    segments = []
    for seg in msg.segments:
        fields = [{"n": i, "value": v} for i, v in enumerate(seg.fields) if i > 0]
        segments.append({"name": seg.name, "fields": fields})
    return segments


def create_app(engine: InterfaceEngine, config: dict) -> FastAPI:
    app = FastAPI(title="HL7 Interface Engine")
    inbound = config.get("inbound", {})
    outbound_cfg = config.get("outbound", {})

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return TEMPLATE.read_text(encoding="utf-8")

    @app.get("/api/stats")
    def stats() -> dict:
        dest_stats = engine.store.destination_stats()
        outbound = []
        for name, dest in engine.destinations.items():
            s = dest_stats.get(name, {})
            state = {"delivered": "up", "failed": "down"}.get(s.get("last_status"), "idle")
            outbound.append({
                "name": name,
                "type": outbound_cfg.get(name, {}).get("type", "custom"),
                "state": state,
                "delivered": s.get("delivered", 0),
                "failed": s.get("failed", 0),
                "last_error": s.get("last_error"),
                "last_at": s.get("last_at"),
            })
        counts = engine.store.status_counts()
        return {
            "inbound": {
                "name": inbound.get("name", "inbound"),
                "port": inbound.get("port"),
                "state": "up",
                "received": sum(counts.values()),
            },
            "outbound": outbound,
            "counts": counts,
        }

    @app.get("/api/messages")
    def messages(limit: int = 50) -> list[dict]:
        return engine.store.recent_messages(min(limit, 500))

    @app.get("/api/messages/{message_id}")
    def message_detail(message_id: int) -> dict:
        msg = engine.store.get_message(message_id)
        if msg is None:
            raise HTTPException(404, "Message not found")
        msg["segments"] = split_segments(msg["raw"])
        return msg

    @app.get("/api/errors")
    def errors() -> list[dict]:
        return engine.store.error_queue()

    @app.post("/api/messages/{message_id}/resend")
    def resend(message_id: int) -> dict:
        # A plain `def` endpoint runs in a worker thread, so the retries inside
        # resend() do not freeze the dashboard for other users.
        if engine.store.get_message(message_id) is None:
            raise HTTPException(404, "Message not found")
        try:
            status = engine.resend(message_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"id": message_id, "status": status}

    return app
