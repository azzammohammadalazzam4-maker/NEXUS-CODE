"""llama.cpp server adapter (https://github.com/ggml-org/llama.cpp).

``llama-server`` exposes an OpenAI-compatible ``/v1/chat/completions`` surface,
so this adapter reuses the OpenAI-compatible implementation with local defaults.
"""

from __future__ import annotations

from nexus.providers.openai import OpenAICompatibleAdapter
from nexus.shared.types import Capability, ProviderType

DEFAULT_BASE_URL = "http://localhost:8080/v1"

LLAMA_CPP_CAPABILITIES = {Capability.TEXT_GENERATION, Capability.STREAMING}


class LlamaCppAdapter(OpenAICompatibleAdapter):
    provider_type = ProviderType.LLAMA_CPP
    default_base_url = DEFAULT_BASE_URL
    default_capabilities = LLAMA_CPP_CAPABILITIES

    def base_url(self) -> str:
        return super().base_url() if self.config.base_url else self.default_base_url
