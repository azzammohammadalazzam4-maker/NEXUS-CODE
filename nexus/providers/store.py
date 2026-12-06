"""Provider persistence and lifecycle.

Non-secret configuration is stored in SQLite; the API key is stored only in the
OS credential store and referenced by an opaque ``api_key_ref``. Adapters are
built on demand and cached.
"""

from __future__ import annotations

from datetime import datetime, timezone

from nexus.core.db import Database, json_dumps, json_loads
from nexus.core.logging_setup import get_logger
from nexus.providers.base import ProviderAdapter
from nexus.providers.factory import build_adapter
from nexus.security.policy import validate_endpoint
from nexus.security.secrets import delete_secret, store_secret
from nexus.shared.errors import ConfigError, NotFoundError
from nexus.shared.schemas import ConnectionTestResult, ProviderConfig
from nexus.shared.types import Capability, ProviderType

log = get_logger("providers.store")

_LOCAL_TYPES = {ProviderType.OLLAMA, ProviderType.LLAMA_CPP}


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_config(row: dict) -> ProviderConfig:
    return ProviderConfig(
        id=row["id"],
        name=row["name"],
        provider_type=ProviderType(row["provider_type"]),
        base_url=row["base_url"],
        api_key_ref=row["api_key_ref"],
        default_model=row["default_model"],
        enabled=bool(row["enabled"]),
        is_local=bool(row["is_local"]),
        timeout=row["timeout"],
        custom_headers=json_loads(row["custom_headers_json"], {}),
        declared_capabilities={Capability(c) for c in json_loads(row["declared_capabilities_json"], [])},
        models=json_loads(row["models_json"], []),
        fallback_provider_ids=json_loads(row["fallback_provider_ids_json"], []),
        extra=json_loads(row["extra_json"], {}),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class ProviderStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._adapters: dict[str, ProviderAdapter] = {}

    # -- validation ------------------------------------------------------- #
    def validate(self, config: ProviderConfig) -> None:
        if not config.id or not config.id.strip():
            raise ConfigError("Provider id is required.")
        if config.provider_type == ProviderType.CUSTOM_OPENAI and not config.base_url:
            raise ConfigError("Custom OpenAI-compatible providers require a base URL.")
        if config.base_url:
            validate_endpoint(config.base_url, allow_internal=config.is_local)
        if config.timeout <= 0:
            raise ConfigError("Timeout must be greater than zero.")

    # -- CRUD ------------------------------------------------------------- #
    def add(self, config: ProviderConfig, api_key: str | None = None) -> ProviderConfig:
        if config.provider_type in _LOCAL_TYPES:
            config.is_local = True
        ref = config.api_key_ref or f"provider:{config.id}"
        config.api_key_ref = ref
        self.validate(config)
        if api_key:
            store_secret(ref, api_key)
        now = _utc()
        self.db.execute(
            """INSERT OR REPLACE INTO model_providers
               (id, name, provider_type, base_url, api_key_ref, default_model, enabled, is_local,
                timeout, custom_headers_json, declared_capabilities_json, models_json,
                fallback_provider_ids_json, extra_json, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                config.id,
                config.name,
                config.provider_type.value,
                config.base_url,
                ref,
                config.default_model,
                int(config.enabled),
                int(config.is_local),
                config.timeout,
                json_dumps(config.custom_headers),
                json_dumps([c.value for c in config.declared_capabilities]),
                json_dumps(config.models),
                json_dumps(config.fallback_provider_ids),
                json_dumps(config.extra),
                config.created_at.isoformat() if isinstance(config.created_at, datetime) else now,
                now,
            ),
        )
        log.info("Saved provider '%s' (%s)", config.id, config.provider_type.value)
        return self.get(config.id)  # type: ignore[return-value]

    def get(self, provider_id: str) -> ProviderConfig | None:
        row = self.db.query_one("SELECT * FROM model_providers WHERE id = ?", (provider_id,))
        return _row_to_config(row) if row else None

    def require(self, provider_id: str) -> ProviderConfig:
        config = self.get(provider_id)
        if config is None:
            raise NotFoundError(f"Provider '{provider_id}' not found.")
        return config

    def list(self, *, enabled_only: bool = False) -> list[ProviderConfig]:
        sql = "SELECT * FROM model_providers"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY created_at"
        return [_row_to_config(r) for r in self.db.query(sql)]

    def update(self, provider_id: str, **fields) -> ProviderConfig:
        config = self.require(provider_id)
        for key, value in fields.items():
            if value is None:
                continue
            setattr(config, key, value)
        config.updated_at = datetime.now(timezone.utc)
        self._adapters.pop(provider_id, None)
        return self.add(config, api_key=None)

    def set_enabled(self, provider_id: str, enabled: bool) -> ProviderConfig:
        return self.update(provider_id, enabled=enabled)

    def delete(self, provider_id: str) -> bool:
        config = self.get(provider_id)
        if config is None:
            return False
        self.db.execute("DELETE FROM model_providers WHERE id = ?", (provider_id,))
        if config.api_key_ref:
            delete_secret(config.api_key_ref)
        self._adapters.pop(provider_id, None)
        log.info("Deleted provider '%s'", provider_id)
        return True

    # -- adapter access --------------------------------------------------- #
    def get_adapter(self, provider_id: str) -> ProviderAdapter:
        if provider_id not in self._adapters:
            config = self.require(provider_id)
            self._adapters[provider_id] = build_adapter(config)
        return self._adapters[provider_id]

    def set_adapter(self, provider_id: str, adapter: ProviderAdapter) -> None:
        """Inject an adapter (used by tests with mocked clients)."""
        self._adapters[provider_id] = adapter

    async def aclose(self) -> None:
        for adapter in list(self._adapters.values()):
            await adapter.aclose()
        self._adapters.clear()

    # -- connection test history ----------------------------------------- #
    def save_connection_test(self, result: ConnectionTestResult) -> None:
        self.db.execute(
            """INSERT INTO connection_tests (provider_id, model_id, status, latency_ms, message, created_at)
               VALUES (?,?,?,?,?,?)""",
            (
                result.provider_id or "",
                result.model_id,
                result.status.value,
                result.latency_ms,
                result.message[:500],
                _utc(),
            ),
        )

    def recent_connection_tests(self, provider_id: str, limit: int = 10) -> list[dict]:
        return self.db.query(
            "SELECT * FROM connection_tests WHERE provider_id = ? ORDER BY id DESC LIMIT ?",
            (provider_id, limit),
        )
