# Provider Development

This guide explains how to add a new provider adapter to NEXUS in the same way
the built-in adapters are written. Read `nexus/providers/base.py` first — it is
the contract.

## The contract

Every adapter subclasses `ProviderAdapter` and implements:

```python
class ProviderAdapter(ABC):
    provider_type: ProviderType

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]: ...

    @abstractmethod
    async def generate(self, req: GenerationRequest) -> GenerationResult: ...

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        # default: single non-streaming result; override for real streaming
```

The engine only ever sees `GenerationRequest` / `GenerationResult`, `ModelInfo`
and `StreamChunk` — never raw provider HTTP.

## Steps to add a provider

### 1. Add the provider type

Add a member to `ProviderType` in `nexus/shared/types.py`:

```python
class ProviderType(StrEnum):
    ...
    MY_PROVIDER = "my_provider"
```

### 2. Write the adapter

Create `nexus/providers/my_provider.py`:

```python
from __future__ import annotations

from typing import AsyncIterator

from nexus.providers.base import ProviderAdapter, raise_for_response, translate_http_error
from nexus.shared.errors import ProviderError
from nexus.shared.schemas import (
    GenerationRequest, GenerationResult, ModelInfo, StreamChunk, TokenUsage,
)
from nexus.shared.types import Capability, ProviderType

DEFAULT_BASE_URL = "https://api.my-provider.example/v1"
MY_CAPABILITIES = {Capability.TEXT_GENERATION, Capability.STREAMING}


class MyProviderAdapter(ProviderAdapter):
    provider_type = ProviderType.MY_PROVIDER

    def _url(self, path: str) -> str:
        base = (self.config.base_url or DEFAULT_BASE_URL).rstrip("/")
        return f"{base}/{path.lstrip('/')}"

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()          # content-type + custom headers
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def list_models(self) -> list[ModelInfo]:
        try:
            resp = await self.client.get(self._url("models"), headers=self._headers())
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)              # raises typed errors on non-2xx
        return [
            ModelInfo(
                provider_id=self.config.id,
                model_id=entry["id"],
                display_name=entry.get("name", entry["id"]),
                provider_type=self.provider_type,
                capabilities=set(MY_CAPABILITIES) | set(self.config.declared_capabilities),
                is_local=self.config.is_local,
            )
            for entry in resp.json().get("data", [])
        ]

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        import time
        start = time.perf_counter()
        payload = {
            "model": req.model,
            "messages": [{"role": m.role.value, "content": m.content} for m in req.messages],
        }
        try:
            resp = await self.client.post(
                self._url("chat"), headers=self._headers(), json=payload,
                timeout=req.timeout or self.config.timeout,
            )
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        data = resp.json()
        return GenerationResult(
            text=data["output"],
            usage=TokenUsage(input_tokens=data.get("in"), output_tokens=data.get("out")),
            model=data.get("model", req.model),
            provider_id=self.config.id,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        result = await self.generate(req)
        yield StreamChunk(delta_text=result.text, done=True, usage=result.usage)
```

### 3. Register it in the factory

Add the class to `_ADAPTERS` in `nexus/providers/factory.py`:

```python
from nexus.providers.my_provider import MyProviderAdapter

_ADAPTERS = {
    ...
    ProviderType.MY_PROVIDER: MyProviderAdapter,
}
```

### 4. Ship capabilities, not guesses

- Only declare a `Capability` when the provider/model actually supports it.
- Unknown values (context window, pricing, max output) must stay `None`; the
  registry never invents them.
- Per-model overrides live in the registry and are preserved across refreshes.

## Rules the built-in adapters follow

- Use `self.base_url()` (which validates the endpoint and blocks SSRF targets) —
  or replicate the same validation for a non-standard base.
- Route **all** HTTP failures through `raise_for_response` and
  `translate_http_error` so the router can reason about retryability uniformly.
- Never log or return secrets. Never raise bare exceptions that hide the cause.
- Return real data; raise a typed error when the provider returns something
  unexpected (e.g. no choices).

## Testing your adapter

Follow `tests/test_providers.py`. The standard pattern is deterministic and
offline: build the adapter with an `httpx.AsyncClient` whose transport is mocked
with `respx`, or inject a `FakeAdapter`-style double. Verify:

- model discovery parsing,
- generation parsing (text, tool calls, usage),
- error translation (`401 → ProviderAuthError`, `429 → ProviderRateLimitError`,
  `5xx → retryable ProviderError`, timeouts → `ProviderTimeoutError`),
- streaming chunk parsing when implemented.

The default suite never needs paid credentials; add any real-network test as an
optional, credential-gated test.
