"""SQLite message store and error queue.

Every message that arrives is recorded, accepted or not. That record is what
lets you answer "did we get it, and where did it go?", which is most of
production support. The error queue is not a separate place: it is every
message whose status is 'rejected' or 'failed'.

Tables
  messages    one row per inbound message
  deliveries  one row per (message, destination) pair
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at   TEXT NOT NULL,
    control_id    TEXT,
    sending_app   TEXT,
    message_type  TEXT,
    status        TEXT NOT NULL,   -- queued | delivered | failed | rejected | duplicate | filtered
    reason        TEXT,
    raw           TEXT NOT NULL,
    fhir          TEXT             -- JSON list of FHIR resources
);
CREATE TABLE IF NOT EXISTS deliveries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id    INTEGER NOT NULL REFERENCES messages(id),
    destination   TEXT NOT NULL,
    status        TEXT NOT NULL,   -- pending | delivered | failed
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    updated_at    TEXT NOT NULL
);
-- Indexes: without them, each lookup scans the whole table and gets slower
-- as messages pile up (the duplicate check runs for every message).
CREATE INDEX IF NOT EXISTS ix_messages_sender_control ON messages(sending_app, control_id);
CREATE INDEX IF NOT EXISTS ix_messages_status ON messages(status);
CREATE INDEX IF NOT EXISTS ix_deliveries_message ON deliveries(message_id);
"""

ERROR_STATUSES = ("rejected", "failed")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


DURABILITY = {
    # Every commit waits for the disk to confirm. An ACKed message survives a
    # power cut. This is the promise store-and-forward makes, so it is the default.
    "full": "FULL",
    # Commits return before the disk confirms: far faster, but a power cut or
    # OS crash can lose the last few messages even though they were ACKed.
    "normal": "NORMAL",
}


class MessageStore:
    def __init__(self, path: str | Path = ":memory:", durability: str = "full") -> None:
        if durability not in DURABILITY:
            raise ValueError(f"durability must be one of {sorted(DURABILITY)}")
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # One connection shared by the listener and the delivery worker,
        # so every access goes through a lock.
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            if path != ":memory:":
                # Write-ahead log: changes are appended to a log file instead of
                # rewriting the database, so each commit needs fewer disk syncs.
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(f"PRAGMA synchronous={DURABILITY[durability]}")
            self._db.executescript(SCHEMA)

    # -- writes -----------------------------------------------------------
    def add_message(self, *, raw: str, status: str, control_id: str = "",
                    sending_app: str = "", message_type: str = "",
                    reason: str = "", fhir: list | None = None,
                    destinations=()) -> int:
        """Save a message, and its pending deliveries, in ONE transaction.

        One commit instead of two halves the disk syncs, and a crash can never
        leave a queued message without its delivery rows.
        """
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO messages (received_at, control_id, sending_app, message_type,"
                " status, reason, raw, fhir) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (_now(), control_id, sending_app, message_type, status, reason, raw,
                 json.dumps(fhir) if fhir is not None else None),
            )
            if destinations:
                self._db.executemany(
                    "INSERT INTO deliveries (message_id, destination, status, updated_at)"
                    " VALUES (?, ?, 'pending', ?)",
                    [(cur.lastrowid, d, _now()) for d in destinations],
                )
            return cur.lastrowid

    def add_deliveries(self, message_id: int, destinations) -> None:
        with self._lock, self._db:
            self._db.executemany(
                "INSERT INTO deliveries (message_id, destination, status, updated_at)"
                " VALUES (?, ?, 'pending', ?)",
                [(message_id, d, _now()) for d in destinations],
            )

    def update_delivery(self, delivery_id: int, status: str, attempts: int,
                        error: str = "") -> None:
        with self._lock, self._db:
            self._db.execute(
                "UPDATE deliveries SET status = ?, attempts = attempts + ?, last_error = ?,"
                " updated_at = ? WHERE id = ?",
                (status, attempts, error or None, _now(), delivery_id),
            )

    def record_delivery(self, message_id: int, results: list[tuple[int, str, int, str]],
                        status: str, reason: str = "") -> None:
        """Save every destination's result and the message's new status in ONE commit.

        results: (delivery_id, status, attempts, error) for each destination tried.
        """
        now = _now()
        with self._lock, self._db:
            self._db.executemany(
                "UPDATE deliveries SET status = ?, attempts = attempts + ?, last_error = ?,"
                " updated_at = ? WHERE id = ?",
                [(st, attempts, error or None, now, did) for did, st, attempts, error in results],
            )
            self._db.execute("UPDATE messages SET status = ?, reason = ? WHERE id = ?",
                             (status, reason or None, message_id))

    def queued_message_ids(self) -> list[int]:
        """Messages accepted (ACKed) but not yet delivered, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM messages WHERE status = 'queued' ORDER BY id").fetchall()
        return [r["id"] for r in rows]

    def set_status(self, message_id: int, status: str, reason: str = "") -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE messages SET status = ?, reason = ? WHERE id = ?",
                             (status, reason or None, message_id))

    def reset_failed_deliveries(self, message_id: int) -> int:
        """Mark failed deliveries pending again (for resend). Returns how many."""
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE deliveries SET status = 'pending', updated_at = ?"
                " WHERE message_id = ? AND status = 'failed'", (_now(), message_id))
            return cur.rowcount

    # -- reads ------------------------------------------------------------
    def is_duplicate(self, control_id: str, sending_app: str) -> bool:
        """Same sender + control ID already accepted before?"""
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM messages WHERE control_id = ? AND sending_app = ?"
                " AND status IN ('queued', 'delivered', 'failed') LIMIT 1",
                (control_id, sending_app)).fetchone()
        return row is not None

    def get_message(self, message_id: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM messages WHERE id = ?",
                                   (message_id,)).fetchone()
        if row is None:
            return None
        msg = dict(row)
        msg["fhir"] = json.loads(msg["fhir"]) if msg["fhir"] else []
        msg["deliveries"] = self.deliveries_for(message_id)
        return msg

    def deliveries_for(self, message_id: int) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM deliveries WHERE message_id = ? ORDER BY id",
                (message_id,)).fetchall()
        return [dict(r) for r in rows]

    def recent_messages(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, received_at, control_id, sending_app, message_type, status, reason"
                " FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def error_queue(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, received_at, control_id, message_type, status, reason"
                " FROM messages WHERE status IN (?, ?) ORDER BY id DESC",
                ERROR_STATUSES).fetchall()
        return [dict(r) for r in rows]

    def status_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute(
                "SELECT status, COUNT(*) AS n FROM messages GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    def destination_stats(self) -> dict[str, dict]:
        """Per destination: delivered/failed counts and the latest attempt's result.

        The latest result is how the dashboard decides if a thread is up or down.
        """
        with self._lock:
            counts = self._db.execute(
                "SELECT destination, status, COUNT(*) AS n FROM deliveries"
                " GROUP BY destination, status").fetchall()
            # Latest finished attempt per destination, by time updated (a resend
            # updates an old row, so the highest id is not always the newest).
            latest = self._db.execute(
                "SELECT d.destination, d.status, d.last_error, d.updated_at"
                " FROM deliveries d WHERE d.status != 'pending' AND NOT EXISTS ("
                "   SELECT 1 FROM deliveries e WHERE e.destination = d.destination"
                "   AND e.status != 'pending' AND (e.updated_at > d.updated_at"
                "   OR (e.updated_at = d.updated_at AND e.id > d.id)))").fetchall()
        stats: dict[str, dict] = {}
        for r in counts:
            stats.setdefault(r["destination"], {})[r["status"]] = r["n"]
        for r in latest:
            entry = stats.setdefault(r["destination"], {})
            entry["last_status"] = r["status"]
            entry["last_error"] = r["last_error"]
            entry["last_at"] = r["updated_at"]
        return stats

