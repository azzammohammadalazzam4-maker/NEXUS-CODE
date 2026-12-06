"""Usage and cost tracking.

Records only what providers actually report. Estimated costs are clearly labelled
as estimates; missing token/pricing data is stored as ``NULL`` and never invented.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from nexus.core.db import Database
from nexus.shared.schemas import TokenUsage, UsageRecord


class UsageTracker:
    def __init__(self, db: Database) -> None:
        self.db = db

    def record(self, record: UsageRecord) -> None:
        self.db.execute(
            """INSERT INTO usage_records
               (provider_id, model_id, agent_role, project_id, input_tokens, output_tokens,
                cached_tokens, duration_ms, estimated_cost, error, retries, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                record.provider_id,
                record.model_id,
                record.agent_role,
                record.project_id,
                record.input_tokens,
                record.output_tokens,
                record.cached_tokens,
                record.duration_ms,
                record.estimated_cost,
                int(record.error),
                record.retries,
                record.timestamp.isoformat(),
            ),
        )

    def estimate_cost(
        self,
        usage: TokenUsage,
        *,
        input_price_per_1k: float | None,
        output_price_per_1k: float | None,
    ) -> float | None:
        """Estimate cost from known pricing. Returns ``None`` if pricing unknown."""
        if input_price_per_1k is None and output_price_per_1k is None:
            return None
        cost = 0.0
        if usage.input_tokens is not None and input_price_per_1k is not None:
            cost += (usage.input_tokens / 1000.0) * input_price_per_1k
        if usage.output_tokens is not None and output_price_per_1k is not None:
            cost += (usage.output_tokens / 1000.0) * output_price_per_1k
        return round(cost, 6)

    def _group(self, column: str) -> list[dict]:
        rows = self.db.query(
            f"""SELECT {column} AS name,
                       COUNT(*) AS requests,
                       SUM(COALESCE(input_tokens,0)) AS input_tokens,
                       SUM(COALESCE(output_tokens,0)) AS output_tokens,
                       SUM(COALESCE(estimated_cost,0)) AS estimated_cost,
                       SUM(error) AS errors
                FROM usage_records
                WHERE {column} IS NOT NULL
                GROUP BY {column} ORDER BY requests DESC"""
        )
        return rows

    def by_provider(self) -> list[dict]:
        return self._group("provider_id")

    def by_model(self) -> list[dict]:
        return self._group("model_id")

    def by_agent(self) -> list[dict]:
        return self._group("agent_role")

    def by_project(self) -> list[dict]:
        return self._group("project_id")

    def over_time(self, bucket: str = "day") -> list[dict]:
        fmt = {"day": "%Y-%m-%d", "hour": "%Y-%m-%dT%H:00", "month": "%Y-%m"}.get(bucket, "%Y-%m-%d")
        return self.db.query(
            f"""SELECT substr(created_at, 1, {len(datetime.now(timezone.utc).strftime(fmt))}) AS bucket,
                       COUNT(*) AS requests,
                       SUM(COALESCE(estimated_cost,0)) AS estimated_cost
                FROM usage_records GROUP BY bucket ORDER BY bucket"""
        )

    def export_csv(self, path: str | None = None) -> str:
        rows = self.db.query("SELECT * FROM usage_records ORDER BY id")
        buffer = io.StringIO()
        if rows:
            writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        content = buffer.getvalue()
        if path:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(content)
        return content
