"""Unified model registry.

Stores real model metadata discovered from providers plus user overrides
(capabilities, pricing, preferences). Unknown values remain ``None`` — the
registry never invents capabilities or prices.
"""

from __future__ import annotations

from datetime import datetime, timezone

from nexus.core.db import Database, json_dumps, json_loads
from nexus.core.logging_setup import get_logger
from nexus.providers.base import ProviderAdapter
from nexus.shared.schemas import ModelInfo
from nexus.shared.types import Capability, ProviderType

log = get_logger("providers.registry")


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_model(row: dict) -> ModelInfo:
    return ModelInfo(
        provider_id=row["provider_id"],
        model_id=row["model_id"],
        display_name=row["display_name"] or row["model_id"],
        provider_type=ProviderType(row.get("provider_type", ProviderType.CUSTOM_OPENAI))
        if "provider_type" in row
        else ProviderType.CUSTOM_OPENAI,
        context_window=row["context_window"],
        max_output_tokens=row["max_output_tokens"],
        capabilities={Capability(c) for c in json_loads(row["capabilities_json"], [])},
        input_price_per_1k=row["input_price_per_1k"],
        output_price_per_1k=row["output_price_per_1k"],
        is_local=bool(row["is_local"]),
        available=bool(row["available"]),
        user_preferred=bool(row["user_preferred"]),
        metadata=json_loads(row["metadata_json"], {}),
    )


class ModelRegistry:
    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(self, model: ModelInfo) -> None:
        """Insert or update a model, preserving user capability/pricing overrides.

        When a model already exists, discovered capabilities are *unioned* and any
        user-provided pricing/capabilities are kept (never silently dropped).
        """
        existing = self.get(model.provider_id, model.model_id)
        if existing is not None:
            model.capabilities = existing.capabilities | model.capabilities
            model.input_price_per_1k = (
                existing.input_price_per_1k
                if existing.input_price_per_1k is not None
                else model.input_price_per_1k
            )
            model.output_price_per_1k = (
                existing.output_price_per_1k
                if existing.output_price_per_1k is not None
                else model.output_price_per_1k
            )
            model.user_preferred = existing.user_preferred
            model.context_window = model.context_window or existing.context_window
            model.max_output_tokens = model.max_output_tokens or existing.max_output_tokens
        self.db.execute(
            """INSERT OR REPLACE INTO model_configurations
               (provider_id, model_id, display_name, context_window, max_output_tokens,
                capabilities_json, input_price_per_1k, output_price_per_1k, is_local,
                available, user_preferred, metadata_json, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                model.provider_id,
                model.model_id,
                model.display_name,
                model.context_window,
                model.max_output_tokens,
                json_dumps([c.value for c in model.capabilities]),
                model.input_price_per_1k,
                model.output_price_per_1k,
                int(model.is_local),
                int(model.available),
                int(model.user_preferred),
                json_dumps(model.metadata),
                _utc(),
            ),
        )

    def upsert_many(self, models: list[ModelInfo]) -> int:
        for model in models:
            self.upsert(model)
        return len(models)

    def get(self, provider_id: str, model_id: str) -> ModelInfo | None:
        row = self.db.query_one(
            "SELECT mc.*, mp.provider_type AS provider_type "
            "FROM model_configurations mc JOIN model_providers mp ON mp.id = mc.provider_id "
            "WHERE mc.provider_id = ? AND mc.model_id = ?",
            (provider_id, model_id),
        )
        return _row_to_model(row) if row else None

    def list(self, provider_id: str | None = None) -> list[ModelInfo]:
        sql = (
            "SELECT mc.*, mp.provider_type AS provider_type "
            "FROM model_configurations mc JOIN model_providers mp ON mp.id = mc.provider_id"
        )
        params: tuple = ()
        if provider_id:
            sql += " WHERE mc.provider_id = ?"
            params = (provider_id,)
        sql += " ORDER BY mc.provider_id, mc.model_id"
        return [_row_to_model(r) for r in self.db.query(sql, params)]

    def remove(self, provider_id: str, model_id: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM model_configurations WHERE provider_id = ? AND model_id = ?",
            (provider_id, model_id),
        )
        return cur.rowcount > 0

    def set_preferred(self, provider_id: str, model_id: str, preferred: bool) -> None:
        self.db.execute(
            "UPDATE model_configurations SET user_preferred = ?, updated_at = ? "
            "WHERE provider_id = ? AND model_id = ?",
            (int(preferred), _utc(), provider_id, model_id),
        )

    def set_capabilities(self, provider_id: str, model_id: str, capabilities: set[Capability]) -> None:
        self.db.execute(
            "UPDATE model_configurations SET capabilities_json = ?, updated_at = ? "
            "WHERE provider_id = ? AND model_id = ?",
            (json_dumps([c.value for c in capabilities]), _utc(), provider_id, model_id),
        )

    def set_metadata(self, provider_id: str, model_id: str, **fields) -> None:
        """Update pricing/context fields explicitly (user-declared values)."""
        allowed = {"context_window", "max_output_tokens", "input_price_per_1k", "output_price_per_1k", "available"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        clause = ", ".join(f"{k} = ?" for k in sets)
        self.db.execute(
            f"UPDATE model_configurations SET {clause}, updated_at = ? WHERE provider_id = ? AND model_id = ?",
            (*sets.values(), _utc(), provider_id, model_id),
        )

    def set_default_model(self, provider_id: str, model_id: str) -> None:
        self.db.execute(
            "UPDATE model_providers SET default_model = ?, updated_at = ? WHERE id = ?",
            (model_id, _utc(), provider_id),
        )

    async def refresh(self, provider_id: str, adapter: ProviderAdapter) -> list[ModelInfo]:
        """Discover models from a live provider and persist them."""
        models = await adapter.list_models()
        self.upsert_many(models)
        log.info("Refreshed %s models for provider '%s'", len(models), provider_id)
        return models
