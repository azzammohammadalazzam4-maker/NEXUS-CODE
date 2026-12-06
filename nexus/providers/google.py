"""Google Gemini adapter (https://ai.google.dev/gemini-api/docs)."""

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

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

GEMINI_CAPABILITIES = {
    Capability.TEXT_GENERATION,
    Capability.STREAMING,
    Capability.TOOL_CALLING,
    Capability.STRUCTURED_JSON,
    Capability.IMAGE_INPUT,
}


class GoogleAdapter(ProviderAdapter):
    provider_type = ProviderType.GOOGLE

    def _url(self, path: str) -> str:
        base = (self.config.base_url or DEFAULT_BASE_URL).rstrip("/")
        return f"{base}/{path.lstrip('/')}"

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()
        if self.api_key:
            headers["x-goog-api-key"] = self.api_key
        return headers

    # -- models ----------------------------------------------------------- #
    async def list_models(self) -> list[ModelInfo]:
        try:
            resp = await self.client.get(self._url("models"), headers=self._headers())
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        payload = resp.json()
        models: list[ModelInfo] = []
        for entry in payload.get("models", []):
            methods = entry.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            name = entry.get("name", "")
            model_id = name.replace("models/", "", 1)
            models.append(
                ModelInfo(
                    provider_id=self.config.id,
                    model_id=model_id,
                    display_name=entry.get("displayName", model_id),
                    provider_type=self.provider_type,
                    context_window=entry.get("inputTokenLimit"),
                    max_output_tokens=entry.get("outputTokenLimit"),
                    capabilities=set(GEMINI_CAPABILITIES) | set(self.config.declared_capabilities),
                )
            )
        return models

    # -- payload ---------------------------------------------------------- #
    def _contents(self, req: GenerationRequest) -> list[dict[str, Any]]:
        contents: list[dict[str, Any]] = []
        for msg in req.messages:
            contents.append(self._encode_message(msg))
        if req.images:
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {"inlineData": _image_part(url)}
                        if url.startswith("data:")
                        else {"fileData": {"fileUri": url}}
                        for url in req.images
                    ],
                }
            )
        return contents

    def _encode_message(self, msg: ChatMessage) -> dict[str, Any]:
        if msg.role == "system":
            return {"role": "user", "parts": [{"text": msg.content}]}
        if msg.role == "tool":
            return {
                "role": "user",
                "parts": [
                    {
                        "functionResponse": {
                            "name": msg.name or "tool",
                            "response": {"content": msg.content},
                        }
                    }
                ],
            }
        if msg.role == "assistant" and msg.tool_calls:
            return {
                "role": "model",
                "parts": [{"functionCall": {"name": tc.name, "args": tc.arguments}} for tc in msg.tool_calls],
            }
        role = "model" if msg.role == "assistant" else "user"
        return {"role": role, "parts": [{"text": msg.content}]}

    def _system_instruction(self, req: GenerationRequest) -> dict[str, Any] | None:
        parts = [m.content for m in req.messages if m.role == "system" and m.content]
        if req.system:
            parts.insert(0, req.system)
        if not parts:
            return None
        return {"parts": [{"text": "\n\n".join(parts)}]}

    def _build_payload(self, req: GenerationRequest) -> dict[str, Any]:
        config: dict[str, Any] = {}
        if req.temperature is not None:
            config["temperature"] = req.temperature
        if req.max_tokens is not None:
            config["maxOutputTokens"] = req.max_tokens
        if req.response_format == "json":
            config["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {"contents": self._contents(req)}
        if config:
            payload["generationConfig"] = config
        system = self._system_instruction(req)
        if system:
            payload["systemInstruction"] = system
        if req.tools:
            payload["tools"] = [{"functionDeclarations": [_encode_tool(t) for t in req.tools]}]
        return payload

    # -- generation ------------------------------------------------------- #
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        try:
            resp = await self.client.post(
                self._url(f"models/{req.model}:generateContent"),
                headers=self._headers(),
                json=self._build_payload(req),
                timeout=req.timeout or self.config.timeout,
            )
        except Exception as exc:  # noqa: BLE001
            raise translate_http_error(exc) from exc
        raise_for_response(resp)
        return self._parse_response(resp.json(), req.model, start)

    def _parse_response(self, data: dict[str, Any], model: str, start: float) -> GenerationResult:
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderError("Gemini returned no candidates.", retryable=True)
        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts", [])
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, part in enumerate(parts):
            if "text" in part:
                text_parts.append(part["text"])
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    ToolCall(id=f"call_{idx}", name=fc.get("name", ""), arguments=fc.get("args") or {})
                )
        usage = data.get("usageMetadata") or {}
        return GenerationResult(
            text="".join(text_parts),
            tool_calls=tool_calls,
            usage=TokenUsage(
                input_tokens=usage.get("promptTokenCount"),
                output_tokens=usage.get("candidatesTokenCount"),
                cached_tokens=usage.get("cachedContentTokenCount"),
            ),
            model=model,
            provider_id=self.config.id,
            finish_reason=candidate.get("finishReason"),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        try:
            async with self.client.stream(
                "POST",
                self._url(f"models/{req.model}:streamGenerateContent"),
                headers=self._headers(),
                params={"alt": "sse"},
                json=self._build_payload(req),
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
        candidates = payload.get("candidates") or []
        if not candidates:
            return None
        parts = (candidates[0].get("content") or {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if "text" in p)
        return StreamChunk(delta_text=text)


def _encode_tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.parameters or {"type": "object", "properties": {}},
    }


def _image_part(url: str) -> dict[str, Any]:
    header, _, b64 = url.partition(",")
    media_type = header.split(";")[0].replace("data:", "") or "image/png"
    return {"mimeType": media_type, "data": b64}
