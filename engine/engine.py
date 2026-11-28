"""The interface engine: inbound message -> ACK -> route -> transform -> deliver.

The engine uses "store and forward", the same pattern real engines use:

1. Receive a message, then parse, validate, route and transform it.
2. Save it to the message store, queue it for delivery, and ACK the sender.
3. A background worker delivers it to each destination, with retries.

The ACK means "we have it safely", not "every system downstream has it".
That way a slow or broken destination never blocks the sender, and nothing
is lost: failures stay in the store and can be resent.
"""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path

from engine.ack import build_ack
from engine.filters import FilterError, TclFilter
from engine.outbound import build_destinations, send_with_retries
from engine.parser import HL7ParseError, HL7ValidationError, parse_message, validate
from engine.router import Router, RoutingError
from engine.store import MessageStore
from engine.transforms import TRANSFORMS, TransformError

log = logging.getLogger("engine")

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_STOP = object()


class InterfaceEngine:
    def __init__(self, config: dict, store: MessageStore | None = None,
                 destinations: dict | None = None, filters: list | None = None) -> None:
        store_cfg = config.get("store", {})
        self.store = store or MessageStore(store_cfg.get("path", ":memory:"),
                                           store_cfg.get("durability", "full"))
        self.destinations = destinations or build_destinations(config["outbound"])
        self.retry_delays = config.get("delivery", {}).get("retry_delays", [1, 2, 4])
        self.router = Router(config["routes"], set(self.destinations), set(TRANSFORMS))
        # Tcl filters run on every valid message before routing (paths from routes.yaml
        # are relative to the project folder).
        self.filters = filters if filters is not None else [
            TclFilter(PROJECT_ROOT / path) for path in config.get("filters", [])]
        self._queue: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None

    # -- inbound: runs for every message, must be fast -----------------------
    def handle_message(self, raw: str) -> str:
        """Process one inbound message and return the ACK text."""
        try:
            msg = parse_message(raw)
        except HL7ParseError as exc:
            self.store.add_message(raw=raw, status="rejected", reason=str(exc))
            log.warning("Rejected (AR): %s", exc)
            return build_ack("AR", None, reason=str(exc))

        info = dict(raw=raw, control_id=msg.control_id,
                    sending_app=msg.get("MSH-3"), message_type=msg.message_type)
        try:
            validate(msg)
            for tcl_filter in self.filters:
                if tcl_filter(raw) == "KILL":
                    reason = f"Dropped by filter {tcl_filter.name}"
                    self.store.add_message(**info, status="filtered", reason=reason)
                    log.info("Filtered %s: %s", msg.control_id, reason)
                    return build_ack("AA", msg)     # the sender did nothing wrong
            route = self.router.route(msg)
            resources = TRANSFORMS[route.transform](msg)
        except (HL7ValidationError, FilterError, RoutingError, TransformError) as exc:
            self.store.add_message(**info, status="rejected", reason=str(exc))
            log.warning("Rejected (AE) %s: %s", msg.control_id, exc)
            return build_ack("AE", msg, reason=str(exc))

        if self.store.is_duplicate(msg.control_id, info["sending_app"]):
            self.store.add_message(**info, status="duplicate",
                                   reason="Control ID already received")
            log.info("Duplicate %s ignored", msg.control_id)
            return build_ack("AA", msg)

        message_id = self.store.add_message(**info, status="queued", fhir=resources,
                                            destinations=route.destinations)
        self._queue.put(message_id)
        log.info("Accepted %s %s -> %s", msg.message_type, msg.control_id,
                 ", ".join(route.destinations))
        return build_ack("AA", msg)

    # -- outbound: runs in the background worker -----------------------------
    def deliver(self, message_id: int) -> str:
        """Deliver a message to every pending destination. Returns its new status."""
        message = self.store.get_message(message_id)
        failures, results, still_open = [], [], False
        for delivery in message["deliveries"]:
            if delivery["status"] == "delivered":
                continue
            if delivery["status"] != "pending":       # failed earlier and not reset
                still_open = True
                continue
            dest = self.destinations[delivery["destination"]]
            ok, attempts, error = send_with_retries(dest, message["fhir"], self.retry_delays)
            results.append((delivery["id"], "delivered" if ok else "failed", attempts, error))
            if not ok:
                failures.append(f"{dest.name}: {error}")

        status = "failed" if failures or still_open else "delivered"
        # One commit for all destinations. If the engine dies before this line,
        # the message is still 'queued' and is delivered again after restart
        # (at-least-once delivery); FHIR PUT makes the repeat harmless.
        self.store.record_delivery(message_id, results, status, "; ".join(failures))
        log.log(logging.WARNING if failures else logging.INFO,
                "Message %s %s", message_id, status)
        return status

    def resend(self, message_id: int) -> str:
        """Retry the failed destinations of a message (the dashboard's Resend)."""
        if self.store.reset_failed_deliveries(message_id) == 0:
            raise ValueError(f"Message {message_id} has no failed deliveries")
        self.store.set_status(message_id, "queued")
        return self.deliver(message_id)

    # -- background worker -------------------------------------------------
    def start(self) -> None:
        # Recovery: anything ACKed but not delivered before a shutdown or crash
        # goes back on the queue, oldest first, so delivery order is kept.
        pending = self.store.queued_message_ids()
        for message_id in pending:
            self._queue.put(message_id)
        if pending:
            log.info("Recovered %d queued message(s) from the store", len(pending))
        self._worker = threading.Thread(target=self._run_worker, name="delivery", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        if self._worker:
            self._queue.put(_STOP)
            self._worker.join(timeout=5)

    def wait_until_idle(self) -> None:
        """Block until every queued message has been delivered (used by tests)."""
        self._queue.join()

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is _STOP:
                    return
                self.deliver(item)
            except Exception:                       # never let the worker die
                log.exception("Delivery of message %s crashed", item)
            finally:
                self._queue.task_done()
