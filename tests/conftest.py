"""Shared pytest fixtures and test doubles.

Every test runs against an isolated ``NEXUS_HOME`` (a temp directory), an
in-memory secret store and a fresh runtime, so tests never touch the developer's
real configuration, credentials or database.
"""

from __future__ import annotations

from pathlib import Path
from typing import AsyncIterator

import pytest

import nexus.core.config as config_module
from nexus.core.config import get_settings, set_home
from nexus.core.runtime import Runtime, set_runtime
from nexus.providers.base import ProviderAdapter
from nexus.security.secrets import SecretStore, set_secret_store
from nexus.shared.errors import ProviderNetworkError
from nexus.shared.schemas import (
    ConnectionTestResult,
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    ProviderConfig,
    StreamChunk,
    TokenUsage,
)
from nexus.shared.types import Capability, ConnectionStatus, ProviderType


# --------------------------------------------------------------------------- #
# Test doubles
# --------------------------------------------------------------------------- #
class InMemorySecretStore(SecretStore):
    """A credential store that never touches the OS or disk."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def set(self, ref: str, value: str) -> None:
        self.data[ref] = value

    def get(self, ref: str) -> str | None:
        return self.data.get(ref)

    def delete(self, ref: str) -> bool:
        return self.data.pop(ref, None) is not None

    def backend_name(self) -> str:
        return "in-memory(test)"

    def is_secure(self) -> bool:
        return True


def make_models(
    provider_id: str,
    model_ids: list[str],
    *,
    capabilities: set[Capability] | None = None,
    is_local: bool = False,
    context_window: int | None = 128_000,
    available: bool = True,
    provider_type: ProviderType = ProviderType.CUSTOM_OPENAI,
) -> list[ModelInfo]:
    caps = capabilities or {
        Capability.TEXT_GENERATION,
        Capability.STREAMING,
        Capability.TOOL_CALLING,
        Capability.STRUCTURED_JSON,
    }
    return [
        ModelInfo(
            provider_id=provider_id,
            model_id=model_id,
            display_name=model_id,
            provider_type=provider_type,
            capabilities=set(caps),
            is_local=is_local,
            context_window=context_window,
            available=available,
        )
        for model_id in model_ids
    ]


class FakeAdapter(ProviderAdapter):
    """A deterministic, offline provider adapter for tests."""

    provider_type = ProviderType.CUSTOM_OPENAI

    def __init__(
        self,
        config: ProviderConfig,
        *,
        models: list[ModelInfo] | None = None,
        api_key: str | None = None,
        text: str = "fake response",
        fail_times: int = 0,
        fail_with: Exception | None = None,
        usage: TokenUsage | None = None,
        connect_status: ConnectionStatus = ConnectionStatus.CONNECTED,
    ) -> None:
        super().__init__(config, api_key=api_key)
        self._models = models if models is not None else make_models(config.id, ["fake-1"])
        self._text = text
        self.fail_times = fail_times
        self.fail_with = fail_with or ProviderNetworkError("simulated provider failure")
        self.generate_calls = 0
        self.list_calls = 0
        self._usage = usage or TokenUsage(input_tokens=10, output_tokens=5)
        self._connect_status = connect_status

    @property
    def models(self) -> list[ModelInfo]:
        return list(self._models)

    async def list_models(self) -> list[ModelInfo]:
        self.list_calls += 1
        return list(self._models)

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        self.generate_calls += 1
        if self.generate_calls <= self.fail_times:
            raise self.fail_with
        return GenerationResult(
            text=self._text,
            model=req.model,
            provider_id=self.config.id,
            usage=self._usage,
            latency_ms=12.5,
            finish_reason="stop",
        )

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        result = await self.generate(req)
        yield StreamChunk(delta_text=result.text, done=True, usage=result.usage)

    async def test_connection(self, model_id: str | None = None) -> ConnectionTestResult:
        return ConnectionTestResult(
            status=self._connect_status,
            message="fake connection test",
            provider_id=self.config.id,
            model_id=model_id,
        )


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def isolate_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point NEXUS at a temp home, reset caches, use an in-memory secret store."""
    monkeypatch.setenv("NEXUS_HOME", str(tmp_path))
    monkeypatch.delenv("NEXUS_API_TOKEN", raising=False)
    set_home(tmp_path)
    config_module._settings = None
    set_runtime(None)
    set_secret_store(InMemorySecretStore())
    yield
    set_runtime(None)
    set_secret_store(None)
    config_module._settings = None


@pytest.fixture
def secret_store() -> InMemorySecretStore:
    from nexus.security.secrets import get_secret_store

    store = get_secret_store()
    assert isinstance(store, InMemorySecretStore)
    return store


@pytest.fixture
def runtime() -> Runtime:
    rt = Runtime(get_settings(reload=True))
    set_runtime(rt)
    return rt


@pytest.fixture
def register_provider(runtime: Runtime):
    """Return a helper that registers a provider backed by a :class:`FakeAdapter`."""

    def _register(
        provider_id: str = "fake",
        *,
        models: list[ModelInfo] | None = None,
        is_local: bool = False,
        base_url: str | None = None,
        api_key: str | None = "test-key",
        adapter: FakeAdapter | None = None,
        fail_times: int = 0,
        text: str = "fake response",
        connect_status: ConnectionStatus = ConnectionStatus.CONNECTED,
        **config_kwargs,
    ) -> tuple[ProviderConfig, FakeAdapter]:
        ptype = ProviderType.OLLAMA if is_local else ProviderType.CUSTOM_OPENAI
        url = base_url or ("http://localhost:11434/v1" if is_local else "https://api.example.com/v1")
        model_list = models if models is not None else make_models(provider_id, ["fake-1"], is_local=is_local)
        config = ProviderConfig(
            id=provider_id,
            name=provider_id,
            provider_type=ptype,
            base_url=url,
            is_local=is_local,
            default_model=model_list[0].model_id if model_list else None,
            **config_kwargs,
        )
        runtime.provider_store.add(config, api_key=api_key)
        ad = adapter or FakeAdapter(
            config, models=model_list, api_key=api_key,
            fail_times=fail_times, text=text, connect_status=connect_status,
        )
        runtime.provider_store.set_adapter(provider_id, ad)
        runtime.registry.upsert_many(ad.models)
        return config, ad

    return _register
