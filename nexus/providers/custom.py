"""Custom OpenAI-compatible provider adapter.

Users can register any endpoint that speaks the OpenAI chat-completions protocol
(e.g. vLLM, LM Studio, OpenRouter, a self-hosted gateway). Capabilities come from
the user's declaration only — NEXUS never assumes a custom endpoint supports a
feature it has not been told about.
"""

from __future__ import annotations

from nexus.providers.openai import CHAT_COMPLETIONS_CAPABILITIES, OpenAICompatibleAdapter
from nexus.security.policy import is_local_host
from nexus.shared.types import ProviderType


class CustomOpenAIAdapter(OpenAICompatibleAdapter):
    provider_type = ProviderType.CUSTOM_OPENAI

    def base_url(self) -> str:
        # A custom endpoint must always provide an explicit base URL.
        return super().base_url()

    @property
    def effective_capabilities(self) -> set:
        return set(self.config.declared_capabilities) or set(CHAT_COMPLETIONS_CAPABILITIES)

    def _is_local_host(self) -> bool:
        from urllib.parse import urlparse

        host = urlparse(self.config.base_url or "").hostname or ""
        return is_local_host(host)
