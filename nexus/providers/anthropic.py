"""Anthropic Messages API adapter (https://docs.anthropic.com)."""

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

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_MAX_TOKENS = 4096

ANTHROPIC_CAPABILITIES = {
    Capability.TEXT_GENERATION,
    Capability.STREAMING,
    Capability.TOOL_CALLING,
    Capability.IMAGE_INPUT,
}


class AnthropicAdapter(ProviderAdapter):
    provider_type = ProviderType.ANTHROPIC

    def _url(self, path: str) -> str:
        base = self.config.base_url or DEFAULT_BASE_URL
        return f"{base.rstrip('/')}/{path.lstrip('/')}"

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()
        headers.setdefault("anthropic-version", ANTHROPIC_VERSION)
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    # -- models ----------------------------------------------------------- #
    async def list_models(self) -> list[ModelInfo]:
        try:
            resp = await self.client.get(self._url("/v1/models"), headers=self._headers())
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        payload = resp.json()
        models: list[ModelInfo] = []
        for entry in payload.get("data", []):
            model_id = entry.get("id")
            if not model_id:
                continue
            models.append(
                ModelInfo(
                    provider_id=self.config.id,
                    model_id=model_id,
                    display_name=entry.get("display_name", model_id),
                    provider_type=self.provider_type,
                    capabilities=set(ANTHROPIC_CAPABILITIES)
                    | set(self.config.declared_capabilities),
                )
            )
        return models

    # -- payload ---------------------------------------------------------- #
    def _build_messages(self, req: GenerationRequest) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        for msg in req.messages:
            if msg.role == "system":
                continue  # folded into the top-level system parameter
            if msg.role == "tool":
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": msg.tool_call_id or "",
                                "content": msg.content,
                            }
                        ],
                    }
                )
            elif msg.role == "assistant" and msg.tool_calls:
                content: list[dict[str, Any]] = []
                if msg.content:
                    content.append({"type": "text", "text": msg.content})
                for tc in msg.tool_calls:
                    content.append(
                        {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments}
                    )
                messages.append({"role": "assistant", "content": content})
            else:
                messages.append({"role": msg.role.value, "content": msg.content})

        if req.images:
            self._attach_images(messages, req.images)
        return messages

    def _attach_images(self, messages: list[dict[str, Any]], images: list[str]) -> None:
        blocks = [_image_block(url) for url in images]
        for msg in reversed(messages):
            if msg.get("role") == "user":
                existing = msg.get("content")
                if isinstance(existing, str):
                    msg["content"] = [{"type": "text", "text": existing}] + blocks
                elif isinstance(existing, list):
                    msg["content"] = existing + blocks
                return
        messages.append({"role": "user", "content": blocks})

    def _system_prompt(self, req: GenerationRequest) -> str | None:
        parts = [m.content for m in req.messages if m.role == "system" and m.content]
        if req.system:
            parts.insert(0, req.system)
        return "\n\n".join(parts) if parts else None

    def _build_payload(self, req: GenerationRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "max_tokens": req.max_tokens or DEFAULT_MAX_TOKENS,
            "messages": self._build_messages(req),
        }
        system = self._system_prompt(req)
        if system:
            payload["system"] = system
        if req.temperature is not None:
            payload["temperature"] = req.temperature
        if req.tools:
            payload["tools"] = [_encode_tool(t) for t in req.tools]
        if stream:
            payload["stream"] = True
        return payload

    # -- generation ------------------------------------------------------- #
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        try:
            resp = await self.client.post(
                self._url("/v1/messages"),
                headers=self._headers(),
                json=self._build_payload(req, stream=False),
                timeout=req.timeout or self.config.timeout,
            )
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        data = resp.json()
        return self._parse_message(data, req.model, start)

    def _parse_message(self, data: dict[str, Any], model: str, start: float) -> GenerationResult:
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in data.get("content", []):
            if block.get("type") == "text":
                text_parts.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    ToolCall(id=block.get("id", ""), name=block.get("name", ""), arguments=block.get("input") or {})
                )
        usage = data.get("usage") or {}
        return GenerationResult(
            text="".join(text_parts),
            tool_calls=tool_calls,
            usage=TokenUsage(
                input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"),
                cached_tokens=usage.get("cache_read_input_tokens"),
            ),
            model=data.get("model", model),
            provider_id=self.config.id,
            finish_reason=data.get("stop_reason"),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(req, stream=True)
        try:
            async with self.client.stream(
                "POST",
                self._url("/v1/messages"),
                headers=self._headers(),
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
        if not line.startswith("data:"):
            return None
        data = line[len("data:") :].strip()
        if not data:
            return None
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            return None
        event_type = payload.get("type")
        if event_type == "content_block_delta":
            delta = payload.get("delta") or {}
            if delta.get("type") == "text_delta":
                return StreamChunk(delta_text=delta.get("text", ""))
            if delta.get("type") == "input_json_delta":
                return StreamChunk(tool_call_delta={"partial_json": delta.get("partial_json", "")})
            return None
        if event_type == "message_delta":
            usage = payload.get("usage") or {}
            return StreamChunk(usage=TokenUsage(output_tokens=usage.get("output_tokens")))
        if event_type == "message_stop":
            return StreamChunk(done=True)
        return None


def _encode_tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.parameters or {"type": "object", "properties": {}},
    }


def _image_block(url: str) -> dict[str, Any]:
    if url.startswith("data:"):
        header, _, b64 = url.partition(",")
        media_type = header.split(";")[0].replace("data:", "") or "image/png"
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        }
    return {"type": "image", "source": {"type": "url", "url": url}}
