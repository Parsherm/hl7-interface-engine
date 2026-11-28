"""Tests for the SQLite message store settings."""

import pytest

from engine.store import MessageStore


def test_file_store_uses_wal_and_full_durability_by_default(tmp_path):
    store = MessageStore(tmp_path / "engine.db")
    assert store._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert store._db.execute("PRAGMA synchronous").fetchone()[0] == 2      # 2 = FULL


def test_normal_durability_is_opt_in(tmp_path):
    store = MessageStore(tmp_path / "engine.db", durability="normal")
    assert store._db.execute("PRAGMA synchronous").fetchone()[0] == 1      # 1 = NORMAL


def test_unknown_durability_is_rejected():
    with pytest.raises(ValueError):
        MessageStore(durability="fast")


def test_message_and_deliveries_saved_together():
    store = MessageStore()
    mid = store.add_message(raw="x", status="queued", control_id="C1",
                            sending_app="APP", destinations=["a", "b"])
    assert [d["destination"] for d in store.deliveries_for(mid)] == ["a", "b"]


def test_duplicate_check_uses_an_index():
    store = MessageStore()
    plan = store._db.execute(
        "EXPLAIN QUERY PLAN SELECT 1 FROM messages WHERE control_id = ? AND sending_app = ?"
        " AND status IN ('queued', 'delivered', 'failed')", ("C1", "APP")).fetchall()
    assert "ix_messages_sender_control" in " ".join(str(tuple(r)) for r in plan)
