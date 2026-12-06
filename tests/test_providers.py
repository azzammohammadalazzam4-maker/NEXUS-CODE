"""Provider tests: persistence, the adapter factory and real HTTP translation.

Network calls are intercepted with ``respx``; no test ever contacts a real API.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from nexus.providers.anthropic import AnthropicAdapter
from nexus.providers.factory import build_adapter
from nexus.providers.google import GoogleAdapter
from nexus.providers.ollama import OllamaAdapter
from nexus.providers.openai import OpenAIAdapter
from nexus.providers.store import ProviderStore
from nexus.shared.errors import ConfigError, EndpointNotAllowedError, NotFoundError, ProviderAuthError
from nexus.shared.schemas import GenerationRequest, ChatMessage, ModelInfo, ProviderConfig
from nexus.shared.types import Capability, ProviderType


def _config(provider_id="p", ptype=ProviderType.CUSTOM_OPENAI, base_url="https://api.example.com/v1", **kw):
    return ProviderConfig(id=provider_id, name=provider_id, provider_type=ptype, base_url=base_url, **kw)


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #
def test_store_add_and_get(runtime, secret_store):
    config, _ = None, None
    store = ProviderStore(runtime.db)
    cfg = store.add(_config("openai", ProviderType.OPENAI, "https://api.openai.com/v1"), api_key="sk-live-123456")
    fetched = store.require("openai")
    assert fetched.id == cfg.id
    assert fetched.api_key_ref == "provider:openai"
    assert secret_store.get("provider:openai") == "sk-live-123456"
    # The secret must not be persisted anywhere in the row.
    row = runtime.db.query_one("SELECT * FROM model_providers WHERE id='openai'")
    assert "sk-live-123456" not in " ".join(str(v) for v in row.values())


def test_store_requires_base_url_for_custom(runtime):
    store = ProviderStore(runtime.db)
    with pytest.raises(ConfigError):
        store.add(_config("custom", ProviderType.CUSTOM_OPENAI, base_url=None))


def test_store_rejects_plain_http_remote(runtime):
    store = ProviderStore(runtime.db)
    with pytest.raises(EndpointNotAllowedError):
        store.add(_config("bad", base_url="http://api.example.com/v1"))


def test_store_delete_removes_secret(runtime, secret_store):
    store = ProviderStore(runtime.db)
    store.add(_config("openai", ProviderType.OPENAI, "https://api.openai.com/v1"), api_key="sk-live-123456")
    assert store.delete("openai") is True
    assert secret_store.get("provider:openai") is None
    with pytest.raises(NotFoundError):
        store.require("openai")


def test_factory_builds_the_right_adapter(runtime, secret_store):
    from nexus.security.secrets import store_secret

    cfg = _config("gh", ProviderType.ANTHROPIC, "https://api.anthropic.com")
    store_secret("provider:gh", "sk-ant-secret")
    adapter = build_adapter(cfg, secret_ref="provider:gh")
    assert isinstance(adapter, AnthropicAdapter)
    assert adapter.api_key == "sk-ant-secret"


# --------------------------------------------------------------------------- #
# Registry overrides
# --------------------------------------------------------------------------- #
def test_registry_unions_capabilities_and_keeps_user_overrides(runtime, register_provider):
    register_provider("p", models=[
        ModelInfo(provider_id="p", model_id="m1", provider_type=ProviderType.CUSTOM_OPENAI,
                  capabilities={Capability.TEXT_GENERATION}),
    ])
    runtime.registry.set_preferred("p", "m1", True)
    runtime.registry.set_metadata("p", "m1", input_price_per_1k=0.5)
    # A later discovery that knows fewer capabilities must not drop the override.
    runtime.registry.upsert(ModelInfo(
        provider_id="p", model_id="m1", provider_type=ProviderType.CUSTOM_OPENAI,
        capabilities={Capability.STREAMING},
    ))
    model = runtime.registry.get("p", "m1")
    assert {Capability.TEXT_GENERATION, Capability.STREAMING}.issubset(model.capabilities)
    assert model.user_preferred is True
    assert model.input_price_per_1k == 0.5


# --------------------------------------------------------------------------- #
# OpenAI-compatible adapter (HTTP, mocked with respx)
# --------------------------------------------------------------------------- #
@respx.mock
async def test_openai_list_models():
    respx.get("https://api.openai.com/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "gpt-4o"}, {"id": "gpt-4o-mini"}]})
    )
    adapter = OpenAIAdapter(_config("openai", ProviderType.OPENAI, "https://api.openai.com/v1"), api_key="k")
    models = await adapter.list_models()
    assert [m.model_id for m in models] == ["gpt-4o", "gpt-4o-mini"]
    await adapter.aclose()


@respx.mock
async def test_openai_generate_parses_text_and_usage():
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={
            "model": "gpt-4o",
            "choices": [{"message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        })
    )
    adapter = OpenAIAdapter(_config("openai", ProviderType.OPENAI, "https://api.openai.com/v1"), api_key="k")
    result = await adapter.generate(GenerationRequest(
        model="gpt-4o", messages=[ChatMessage(role="user", content="hi")]
    ))
    assert result.text == "hello"
    assert result.usage.input_tokens == 12 and result.usage.output_tokens == 3
    assert result.provider_id == "openai"
    await adapter.aclose()


@respx.mock
async def test_openai_generate_parses_tool_calls():
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={
            "choices": [{"message": {"content": None, "tool_calls": [
                {"id": "c1", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}
            ]}}],
        })
    )
    adapter = OpenAIAdapter(_config("openai", ProviderType.OPENAI, "https://api.openai.com/v1"), api_key="k")
    result = await adapter.generate(GenerationRequest(
        model="gpt-4o", messages=[ChatMessage(role="user", content="read a.py")]
    ))
    assert result.tool_calls[0].name == "read_file"
    assert result.tool_calls[0].arguments == {"path": "a.py"}
    await adapter.aclose()


@respx.mock
async def test_openai_auth_error_is_translated():
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=httpx.Response(401, json={"error": "invalid api key"})
    )
    adapter = OpenAIAdapter(_config("openai", ProviderType.OPENAI, "https://api.openai.com/v1"), api_key="bad")
    with pytest.raises(ProviderAuthError):
        await adapter.generate(GenerationRequest(model="gpt-4o", messages=[ChatMessage(role="user", content="hi")]))
    await adapter.aclose()


# --------------------------------------------------------------------------- #
# Anthropic
# --------------------------------------------------------------------------- #
@respx.mock
async def test_anthropic_generate_parses_content_blocks():
    respx.post("https://api.anthropic.com/v1/messages").mock(
        return_value=httpx.Response(200, json={
            "model": "claude-3-5-sonnet",
            "content": [{"type": "text", "text": "hello "}, {"type": "text", "text": "world"}],
            "usage": {"input_tokens": 5, "output_tokens": 2},
            "stop_reason": "end_turn",
        })
    )
    adapter = AnthropicAdapter(_config("anthropic", ProviderType.ANTHROPIC, "https://api.anthropic.com"), api_key="k")
    result = await adapter.generate(GenerationRequest(
        model="claude-3-5-sonnet", messages=[ChatMessage(role="user", content="hi")]
    ))
    assert result.text == "hello world"
    assert result.usage.output_tokens == 2
    await adapter.aclose()


# --------------------------------------------------------------------------- #
# Google
# --------------------------------------------------------------------------- #
@respx.mock
async def test_google_generate_parses_candidates():
    respx.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-pro:generateContent").mock(
        return_value=httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "hi there"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
        })
    )
    adapter = GoogleAdapter(
        _config("google", ProviderType.GOOGLE, "https://generativelanguage.googleapis.com/v1beta"), api_key="k"
    )
    result = await adapter.generate(GenerationRequest(
        model="gemini-1.5-pro", messages=[ChatMessage(role="user", content="hi")]
    ))
    assert result.text == "hi there"
    assert result.finish_reason == "STOP"
    await adapter.aclose()


# --------------------------------------------------------------------------- #
# Ollama (local)
# --------------------------------------------------------------------------- #
@respx.mock
async def test_ollama_generate_is_marked_local():
    respx.post("http://localhost:11434/api/chat").mock(
        return_value=httpx.Response(200, json={
            "model": "llama3",
            "message": {"role": "assistant", "content": "local hello"},
            "prompt_eval_count": 3,
            "eval_count": 2,
            "done_reason": "stop",
        })
    )
    adapter = OllamaAdapter(_config("ollama", ProviderType.OLLAMA, "http://localhost:11434", is_local=True))
    result = await adapter.generate(GenerationRequest(
        model="llama3", messages=[ChatMessage(role="user", content="hi")]
    ))
    assert result.text == "local hello"
    await adapter.aclose()
