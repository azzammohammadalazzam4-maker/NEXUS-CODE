"""High-level provider management used by the CLI and the API."""

from __future__ import annotations

from nexus.core.logging_setup import get_logger
from nexus.providers.registry import ModelRegistry
from nexus.providers.store import ProviderStore
from nexus.shared.schemas import ConnectionTestResult, ModelInfo, ProviderConfig
from nexus.shared.types import ConnectionStatus

log = get_logger("providers.manager")


class ProviderManager:
    def __init__(self, store: ProviderStore, registry: ModelRegistry) -> None:
        self.store = store
        self.registry = registry

    # -- configuration ---------------------------------------------------- #
    def add_provider(
        self,
        *,
        provider_id: str,
        name: str,
        provider_type: str,
        base_url: str | None = None,
        api_key: str | None = None,
        default_model: str | None = None,
        is_local: bool = False,
        timeout: float = 60.0,
        custom_headers: dict[str, str] | None = None,
        declared_capabilities: list[str] | None = None,
        fallback_provider_ids: list[str] | None = None,
    ) -> ProviderConfig:
        from nexus.shared.types import Capability, ProviderType

        config = ProviderConfig(
            id=provider_id,
            name=name,
            provider_type=ProviderType(provider_type),
            base_url=base_url,
            default_model=default_model,
            is_local=is_local,
            timeout=timeout,
            custom_headers=custom_headers or {},
            declared_capabilities={Capability(c) for c in (declared_capabilities or [])},
            fallback_provider_ids=fallback_provider_ids or [],
        )
        return self.store.add(config, api_key=api_key)

    def remove_provider(self, provider_id: str) -> bool:
        return self.store.delete(provider_id)

    # -- connection testing ---------------------------------------------- #
    async def test_connection(self, provider_id: str, model_id: str | None = None) -> ConnectionTestResult:
        config = self.store.require(provider_id)
        if not config.enabled:
            return ConnectionTestResult(
                status=ConnectionStatus.UNTESTED,
                message="Provider is disabled.",
                provider_id=provider_id,
            )
        try:
            adapter = self.store.get_adapter(provider_id)
        except Exception as exc:  # noqa: BLE001
            result = ConnectionTestResult(
                status=ConnectionStatus.INVALID_ENDPOINT,
                message=str(exc),
                provider_id=provider_id,
            )
            self.store.save_connection_test(result)
            return result
        result = await adapter.test_connection(model_id or config.default_model)
        if result.provider_id is None:
            result.provider_id = provider_id
        self.store.save_connection_test(result)
        return result

    # -- model discovery -------------------------------------------------- #
    async def refresh_models(self, provider_id: str) -> list[ModelInfo]:
        adapter = self.store.get_adapter(provider_id)
        return await self.registry.refresh(provider_id, adapter)

    def list_models(self, provider_id: str | None = None) -> list[ModelInfo]:
        return self.registry.list(provider_id)

    def set_default_model(self, provider_id: str, model_id: str) -> None:
        self.registry.set_default_model(provider_id, model_id)
