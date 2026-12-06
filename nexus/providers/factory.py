"""Adapter factory: build the right adapter from a :class:`ProviderConfig`."""

from __future__ import annotations

import httpx

from nexus.providers.anthropic import AnthropicAdapter
from nexus.providers.base import ProviderAdapter
from nexus.providers.custom import CustomOpenAIAdapter
from nexus.providers.google import GoogleAdapter
from nexus.providers.llama_cpp import LlamaCppAdapter
from nexus.providers.ollama import OllamaAdapter
from nexus.providers.openai import OpenAIAdapter
from nexus.security.secrets import fetch_secret
from nexus.shared.errors import ConfigError
from nexus.shared.schemas import ProviderConfig
from nexus.shared.types import ProviderType

_ADAPTERS: dict[ProviderType, type[ProviderAdapter]] = {
    ProviderType.OPENAI: OpenAIAdapter,
    ProviderType.ANTHROPIC: AnthropicAdapter,
    ProviderType.GOOGLE: GoogleAdapter,
    ProviderType.OLLAMA: OllamaAdapter,
    ProviderType.LLAMA_CPP: LlamaCppAdapter,
    ProviderType.CUSTOM_OPENAI: CustomOpenAIAdapter,
}


def build_adapter(
    config: ProviderConfig,
    *,
    client: httpx.AsyncClient | None = None,
    secret_ref: str | None = None,
) -> ProviderAdapter:
    """Instantiate the adapter for ``config``, resolving the API key securely.

    The secret is fetched from the OS credential store (or an environment
    variable) and never persisted alongside the config.
    """
    adapter_cls = _ADAPTERS.get(config.provider_type)
    if adapter_cls is None:
        raise ConfigError(f"Unsupported provider type: {config.provider_type}")
    ref = secret_ref if secret_ref is not None else config.api_key_ref
    api_key = fetch_secret(ref)
    return adapter_cls(config, api_key=api_key, client=client)
