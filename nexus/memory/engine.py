"""Persistent project memory.

Memory is always scoped to a project id, so one project's memory can never leak
into another. Secrets are never stored here; callers should store references,
not credentials. A simple keyword search is implemented now; a local vector index
can be added behind the same interface later.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from nexus.core.db import Database, json_dumps, json_loads
from nexus.core.logging_setup import get_logger

log = get_logger("memory")

CATEGORIES = (
    "architecture",
    "decision",
    "convention",
    "important_file",
    "known_bug",
    "fix",
    "preference",
    "execution",
    "design",
)


class MemoryEngine:
    def __init__(self, db: Database) -> None:
        self.db = db

    def remember(
        self,
        project_id: str,
        *,
        category: str,
        key: str,
        value: str,
        importance: float = 0.5,
        metadata: dict | None = None,
    ) -> dict:
        if category not in CATEGORIES:
            raise ValueError(f"Unknown memory category '{category}'. Valid: {', '.join(CATEGORIES)}")
        now = datetime.now(timezone.utc).isoformat()
        existing = self.db.query_one(
            "SELECT id, created_at FROM memory WHERE project_id = ? AND category = ? AND key = ?",
            (project_id, category, key),
        )
        if existing:
            self.db.execute(
                "UPDATE memory SET value = ?, importance = ?, metadata_json = ?, updated_at = ? WHERE id = ?",
                (value, importance, json_dumps(metadata or {}), now, existing["id"]),
            )
            return self.get_by_id(existing["id"])  # type: ignore[return-value]
        mem_id = str(uuid.uuid4())
        self.db.execute(
            """INSERT INTO memory
               (id, project_id, category, key, value, importance, created_at, updated_at, metadata_json)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (mem_id, project_id, category, key, value, importance, now, now, json_dumps(metadata or {})),
        )
        return self.get_by_id(mem_id)  # type: ignore[return-value]

    def get_by_id(self, mem_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM memory WHERE id = ?", (mem_id,))
        return _decode(row) if row else None

    def get(self, project_id: str, category: str, key: str) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM memory WHERE project_id = ? AND category = ? AND key = ?",
            (project_id, category, key),
        )
        return _decode(row) if row else None

    def list(self, project_id: str, *, category: str | None = None) -> list[dict]:
        sql = "SELECT * FROM memory WHERE project_id = ?"
        params: list = [project_id]
        if category:
            sql += " AND category = ?"
            params.append(category)
        sql += " ORDER BY importance DESC, updated_at DESC"
        return [_decode(r) for r in self.db.query(sql, params)]

    def search(self, project_id: str, query: str, *, limit: int = 20) -> list[dict]:
        """Keyword search with a simple relevance score over key+value."""
        terms = [t for t in query.lower().split() if t]
        rows = self.list(project_id)
        scored: list[tuple[float, dict]] = []
        for row in rows:
            haystack = f"{row['key']} {row['value']}".lower()
            hits = sum(haystack.count(term) for term in terms)
            if hits:
                scored.append((hits + row["importance"], row))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [row for _, row in scored[:limit]]

    def forget(self, project_id: str, *, key: str, category: str | None = None) -> int:
        if category:
            cur = self.db.execute(
                "DELETE FROM memory WHERE project_id = ? AND category = ? AND key = ?",
                (project_id, category, key),
            )
        else:
            cur = self.db.execute(
                "DELETE FROM memory WHERE project_id = ? AND key = ?", (project_id, key)
            )
        return cur.rowcount

    def clear(self, project_id: str) -> int:
        cur = self.db.execute("DELETE FROM memory WHERE project_id = ?", (project_id,))
        return cur.rowcount

    def export(self, project_id: str) -> list[dict]:
        return self.list(project_id)


def _decode(row: dict) -> dict:
    row = dict(row)
    row["metadata"] = json_loads(row.pop("metadata_json", "{}"), {})
    return row
