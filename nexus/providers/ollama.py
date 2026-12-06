"""Ollama local-server adapter (https://docs.ollama.com).

Supports model discovery (``/api/tags``) and chat (``/api/chat``) including
NDJSON streaming. Tool calling is only declared when the user marks support,
because it depends on the specific local model.
"""

from __future__ import annotations

import json
import time
from typing import Any, AsyncIterator

from nexus.providers.base import ProviderAdapter, raise_for_response, translate_http_error
from nexus.shared.errors import ProviderError
from nexus.shared.schemas import (
    ChatMessage,
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    StreamChunk,
    TokenUsage,
    ToolCall,
    ToolSpec,
)
from nexus.shared.types import Capability, ProviderType

DEFAULT_BASE_URL = "http://localhost:11434"

OLLAMA_CAPABILITIES = {Capability.TEXT_GENERATION, Capability.STREAMING}


class OllamaAdapter(ProviderAdapter):
    provider_type = ProviderType.OLLAMA

    def _url(self, path: str) -> str:
        base = (self.config.base_url or DEFAULT_BASE_URL).rstrip("/")
        return f"{base}/{path.lstrip('/')}"

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()
        # Ollama Cloud / proxied deployments may require a key; local does not.
        if self.api_key:
            headers.setdefault("Authorization", f"Bearer {self.api_key}")
        return headers

    # -- models ----------------------------------------------------------- #
    async def list_models(self) -> list[ModelInfo]:
        try:
            resp = await self.client.get(self._url("api/tags"), headers=self._headers())
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        payload = resp.json()
        models: list[ModelInfo] = []
        for entry in payload.get("models", []):
            name = entry.get("model") or entry.get("name")
            if not name:
                continue
            models.append(
                ModelInfo(
                    provider_id=self.config.id,
                    model_id=name,
                    display_name=name,
                    provider_type=self.provider_type,
                    capabilities=set(OLLAMA_CAPABILITIES) | set(self.config.declared_capabilities),
                    is_local=True,
                    metadata={"size": entry.get("size"), "details": entry.get("details", {})},
                )
            )
        return models

    # -- payload ---------------------------------------------------------- #
    def _build_messages(self, req: GenerationRequest) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        if req.system:
            messages.append({"role": "system", "content": req.system})
        for msg in req.messages:
            encoded: dict[str, Any] = {"role": msg.role.value, "content": msg.content}
            if msg.tool_calls:
                encoded["tool_calls"] = [
                    {"function": {"name": tc.name, "arguments": tc.arguments}}
                    for tc in msg.tool_calls
                ]
            messages.append(encoded)
        if req.images:
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    msg["images"] = req.images
                    break
        return messages

    def _build_payload(self, req: GenerationRequest, *, stream: bool) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if req.temperature is not None:
            options["temperature"] = req.temperature
        if req.max_tokens is not None:
            options["num_predict"] = req.max_tokens
        if req.response_format == "json":
            options["format"] = "json"
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": self._build_messages(req),
            "stream": stream,
        }
        if options:
            payload["options"] = options
        if req.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters or {"type": "object", "properties": {}},
                    },
                }
                for t in req.tools
            ]
        return payload

    # -- generation ------------------------------------------------------- #
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        try:
            resp = await self.client.post(
                self._url("api/chat"),
                headers=self._headers(),
                json=self._build_payload(req, stream=False),
                timeout=req.timeout or self.config.timeout,
            )
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        data = resp.json()
        message = data.get("message") or {}
        tool_calls = [
            ToolCall(
                id=f"call_{i}",
                name=(tc.get("function") or {}).get("name", ""),
                arguments=(tc.get("function") or {}).get("arguments") or {},
            )
            for i, tc in enumerate(message.get("tool_calls") or [])
        ]
        return GenerationResult(
            text=message.get("content") or "",
            tool_calls=tool_calls,
            usage=TokenUsage(
                input_tokens=data.get("prompt_eval_count"),
                output_tokens=data.get("eval_count"),
            ),
            model=data.get("model", req.model),
            provider_id=self.config.id,
            finish_reason=data.get("done_reason"),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(req, stream=True)
        try:
            async with self.client.stream(
                "POST",
                self._url("api/chat"),
                headers=self._headers(),
                json=payload,
                timeout=req.timeout or self.config.timeout,
            ) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise_for_response(resp)
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk_data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if chunk_data.get("error"):
                        raise ProviderError(str(chunk_data["error"]))
                    message = chunk_data.get("message") or {}
                    done = bool(chunk_data.get("done"))
                    usage = (
                        TokenUsage(
                            input_tokens=chunk_data.get("prompt_eval_count"),
                            output_tokens=chunk_data.get("eval_count"),
                        )
                        if done
                        else None
                    )
                    yield StreamChunk(delta_text=message.get("content", ""), done=done, usage=usage)
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, ProviderError):
                raise
            raise translate_http_error(exc) from exc
