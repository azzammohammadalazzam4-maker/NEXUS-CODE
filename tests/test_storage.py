"""Storage layer tests: migrations, CRUD, transactions, integrity."""

from __future__ import annotations

import pytest

from nexus.core.db import Database, json_dumps, json_loads
from nexus.shared.errors import StorageError

EXPECTED_TABLES = {
    "projects", "sessions", "messages", "tasks", "agents", "agent_executions",
    "model_providers", "model_configurations", "tool_executions", "verification_results",
    "memory", "benchmarks", "user_preferences", "audit_logs", "usage_records",
    "routing_events", "connection_tests", "performance_history",
}


def test_migrate_creates_all_tables(runtime):
    tables = {r["name"] for r in runtime.db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert EXPECTED_TABLES.issubset(tables)


def test_migration_is_idempotent(runtime):
    version = runtime.db.migrate()  # second call is a no-op
    assert version == 1
    applied = runtime.db.query("SELECT version FROM schema_migrations")
    assert [row["version"] for row in applied] == [1]


def test_insert_and_query_round_trip(runtime):
    runtime.db.execute(
        "INSERT INTO projects (id, name, root_path, created_at, updated_at, metadata_json) VALUES (?,?,?,?,?,?)",
        ("p1", "Demo", "/tmp/demo", "2026-01-01", "2026-01-01", json_dumps({"k": 1})),
    )
    row = runtime.db.query_one("SELECT * FROM projects WHERE id = ?", ("p1",))
    assert row["name"] == "Demo"
    assert json_loads(row["metadata_json"]) == {"k": 1}


def test_transaction_rolls_back_on_error(runtime):
    with pytest.raises(RuntimeError):
        with runtime.db.transaction() as conn:
            conn.execute(
                "INSERT INTO projects (id, name, created_at, updated_at) VALUES (?,?,?,?)",
                ("tx", "Rollback", "now", "now"),
            )
            raise RuntimeError("boom")
    assert runtime.db.query_one("SELECT * FROM projects WHERE id = ?", ("tx",)) is None


def test_health_check_reports_ok(runtime):
    ok, detail = runtime.db.healthy()
    assert ok is True
    assert detail == "ok"


def test_opening_a_corrupt_database_raises_storage_error(tmp_path):
    bad = tmp_path / "corrupt.db"
    bad.write_bytes(b"this is not a sqlite database file at all")
    db = Database(bad)
    with pytest.raises(StorageError):
        db.connect()
