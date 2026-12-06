"""OpenAI and OpenAI-compatible chat-completions adapter.

Implements the documented ``/models`` and ``/chat/completions`` endpoints
(https://platform.openai.com/docs). The same class powers custom
OpenAI-compatible endpoints, which is why OpenAI-specific defaults are isolated
in the :class:`OpenAIAdapter` subclass.
"""

from __future__ import annotations

import json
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

# Capabilities of the chat-completions surface itself. Per-model capability
# overrides live in the model registry; unknown capabilities stay undeclared.
CHAT_COMPLETIONS_CAPABILITIES = {
    Capability.TEXT_GENERATION,
    Capability.STREAMING,
    Capability.TOOL_CALLING,
    Capability.STRUCTURED_JSON,
}


class OpenAICompatibleAdapter(ProviderAdapter):
    provider_type = ProviderType.CUSTOM_OPENAI
    default_base_url = "https://api.openai.com/v1"
    default_capabilities = CHAT_COMPLETIONS_CAPABILITIES

    # -- URLs ------------------------------------------------------------- #
    def _url(self, path: str) -> str:
        return f"{self.base_url()}/{path.lstrip('/')}"

    def _auth_headers(self) -> dict[str, str]:
        headers = self._headers()
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    # -- models ----------------------------------------------------------- #
    async def list_models(self) -> list[ModelInfo]:
        try:
            resp = await self.client.get(self._url("models"), headers=self._auth_headers())
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        payload = resp.json()
        entries = payload.get("data", payload if isinstance(payload, list) else [])
        models: list[ModelInfo] = []
        for entry in entries:
            model_id = entry.get("id") if isinstance(entry, dict) else str(entry)
            if not model_id:
                continue
            models.append(
                ModelInfo(
                    provider_id=self.config.id,
                    model_id=model_id,
                    display_name=model_id,
                    provider_type=self.provider_type,
                    capabilities=set(self.default_capabilities)
                    | set(self.config.declared_capabilities),
                    is_local=self.config.is_local,
                )
            )
        return models

    # -- payload builders ------------------------------------------------- #
    def _build_messages(self, req: GenerationRequest) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        if req.system:
            messages.append({"role": "system", "content": req.system})
        for msg in req.messages:
            messages.append(self._encode_message(msg))
        if req.images:
            self._attach_images(messages, req.images)
        return messages

    def _encode_message(self, msg: ChatMessage) -> dict[str, Any]:
        if msg.role == "tool":
            return {
                "role": "tool",
                "tool_call_id": msg.tool_call_id or "",
                "content": msg.content,
            }
        if msg.tool_calls:
            return {
                "role": "assistant",
                "content": msg.content or None,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    }
                    for tc in msg.tool_calls
                ],
            }
        return {"role": msg.role.value, "content": msg.content}

    def _attach_images(self, messages: list[dict[str, Any]], images: list[str]) -> None:
        for msg in reversed(messages):
            if msg.get("role") == "user":
                parts: list[dict[str, Any]] = [{"type": "text", "text": msg.get("content") or ""}]
                parts.extend({"type": "image_url", "image_url": {"url": url}} for url in images)
                msg["content"] = parts
                return
        messages.append(
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": url}} for url in images],
            }
        )

    def _encode_tools(self, tools: list[ToolSpec]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters or {"type": "object", "properties": {}},
                },
            }
            for t in tools
        ]

    def _build_payload(self, req: GenerationRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": self._build_messages(req),
        }
        if req.temperature is not None:
            payload["temperature"] = req.temperature
        if req.max_tokens is not None:
            payload["max_tokens"] = req.max_tokens
        if req.tools:
            payload["tools"] = self._encode_tools(req.tools)
        if req.response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        return payload

    # -- generation ------------------------------------------------------- #
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        import time

        start = time.perf_counter()
        headers = self._auth_headers()
        try:
            resp = await self.client.post(
                self._url("chat/completions"),
                headers=headers,
                json=self._build_payload(req, stream=False),
                timeout=req.timeout or self.config.timeout,
            )
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        data = resp.json()
        return self._parse_completion(data, req.model, start)

    def _parse_completion(
        self, data: dict[str, Any], model: str, start: float
    ) -> GenerationResult:
        import time

        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("Provider returned no choices.", retryable=True)
        choice = choices[0]
        message = choice.get("message") or {}
        tool_calls = [
            ToolCall(
                id=tc.get("id", ""),
                name=(tc.get("function") or {}).get("name", ""),
                arguments=_loads_args((tc.get("function") or {}).get("arguments")),
            )
            for tc in (message.get("tool_calls") or [])
        ]
        usage = data.get("usage") or {}
        return GenerationResult(
            text=message.get("content") or "",
            tool_calls=tool_calls,
            usage=TokenUsage(
                input_tokens=usage.get("prompt_tokens"),
                output_tokens=usage.get("completion_tokens"),
                cached_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            ),
            model=data.get("model", model),
            provider_id=self.config.id,
            finish_reason=choice.get("finish_reason"),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        headers = self._auth_headers()
        payload = self._build_payload(req, stream=True)
        try:
            async with self.client.stream(
                "POST",
                self._url("chat/completions"),
                headers=headers,
                json=payload,
                timeout=req.timeout or self.config.timeout,
            ) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise_for_response(resp)
                async for line in resp.aiter_lines():
                    chunk = self._parse_stream_line(line)
                    if chunk is not None:
                        yield chunk
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, ProviderError):
                raise
            raise translate_http_error(exc) from exc

    def _parse_stream_line(self, line: str) -> StreamChunk | None:
        if not line or not line.startswith("data:"):
            return None
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            return StreamChunk(done=True)
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            return None
        choices = payload.get("choices") or []
        usage_payload = payload.get("usage")
        usage = (
            TokenUsage(
                input_tokens=usage_payload.get("prompt_tokens"),
                output_tokens=usage_payload.get("completion_tokens"),
            )
            if usage_payload
            else None
        )
        if not choices:
            return StreamChunk(usage=usage, done=bool(usage))
        delta = choices[0].get("delta") or {}
        return StreamChunk(
            delta_text=delta.get("content") or "",
            tool_call_delta={"tool_calls": delta["tool_calls"]} if delta.get("tool_calls") else None,
            done=False,
            usage=usage,
        )


class OpenAIAdapter(OpenAICompatibleAdapter):
    provider_type = ProviderType.OPENAI
    default_base_url = "https://api.openai.com/v1"

    def base_url(self) -> str:
        return super().base_url() if self.config.base_url else self.default_base_url


def _loads_args(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}
