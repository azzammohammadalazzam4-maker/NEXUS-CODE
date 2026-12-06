"""Adaptive intelligence: learns routing preferences from real outcomes.

Stores structured performance history and derives confidence-weighted scores.
Guards against small sample sizes misleading the ranking, and never claims to
train or improve model weights.
"""

from __future__ import annotations

from datetime import datetime, timezone

from nexus.core.db import Database
from nexus.shared.types import TaskCategory

MIN_SAMPLES = 3  # below this, a model's history is not trusted for ranking


class AdaptiveIntelligence:
    def __init__(self, db: Database, *, min_samples: int = MIN_SAMPLES) -> None:
        self.db = db
        self.min_samples = min_samples

    def record(
        self,
        *,
        category: TaskCategory | str,
        provider_id: str,
        model_id: str,
        agent_role: str | None,
        success: bool,
        duration_ms: float | None,
        tests_passed: bool | None = None,
    ) -> None:
        cat = category.value if isinstance(category, TaskCategory) else str(category)
        self.db.execute(
            """INSERT INTO performance_history
               (task_category, provider_id, model_id, agent_role, success, duration_ms, tests_passed, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                cat,
                provider_id,
                model_id,
                agent_role,
                int(success),
                duration_ms,
                None if tests_passed is None else int(tests_passed),
                datetime.now(timezone.utc).isoformat(),
            ),
        )

    def stats(self, category: TaskCategory | str, provider_id: str, model_id: str) -> dict:
        cat = category.value if isinstance(category, TaskCategory) else str(category)
        row = self.db.query_one(
            """SELECT COUNT(*) AS samples,
                      AVG(success) AS success_rate,
                      AVG(duration_ms) AS avg_duration_ms,
                      AVG(tests_passed) AS test_pass_rate
               FROM performance_history
               WHERE task_category = ? AND provider_id = ? AND model_id = ?""",
            (cat, provider_id, model_id),
        )
        if not row or not row["samples"]:
            return {"samples": 0, "success_rate": None, "avg_duration_ms": None, "test_pass_rate": None}
        return row

    def model_score(self, category: TaskCategory | str, provider_id: str, model_id: str) -> float | None:
        """Return a reliability score in [0, 1], or ``None`` if data is thin."""
        stats = self.stats(category, provider_id, model_id)
        if stats["samples"] < self.min_samples:
            return None
        success = stats["success_rate"] or 0.0
        # Confidence grows with sample size (capped) to avoid one lucky run.
        confidence = min(stats["samples"] / (self.min_samples * 4), 1.0)
        return round(success * (0.6 + 0.4 * confidence), 4)

    def avg_duration_ms(self, category: TaskCategory | str, provider_id: str, model_id: str) -> float | None:
        stats = self.stats(category, provider_id, model_id)
        if stats["samples"] < self.min_samples:
            return None
        return stats["avg_duration_ms"]

    def rankings(self, category: TaskCategory | str | None = None) -> list[dict]:
        sql = (
            "SELECT task_category, provider_id, model_id, COUNT(*) AS samples, "
            "AVG(success) AS success_rate, AVG(duration_ms) AS avg_duration_ms "
            "FROM performance_history"
        )
        params: tuple = ()
        if category:
            cat = category.value if isinstance(category, TaskCategory) else str(category)
            sql += " WHERE task_category = ?"
            params = (cat,)
        sql += " GROUP BY task_category, provider_id, model_id ORDER BY success_rate DESC"
        rows = self.db.query(sql, params)
        return [r for r in rows if r["samples"] >= self.min_samples]

    def reset(self, category: TaskCategory | str | None = None) -> int:
        if category:
            cat = category.value if isinstance(category, TaskCategory) else str(category)
            cur = self.db.execute("DELETE FROM performance_history WHERE task_category = ?", (cat,))
        else:
            cur = self.db.execute("DELETE FROM performance_history")
        return cur.rowcount

    def export(self) -> list[dict]:
        return self.db.query("SELECT * FROM performance_history ORDER BY id")
