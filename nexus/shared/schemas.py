"""Pydantic schemas forming the shared data contract.

These models are used by the core engine, the provider adapters, the agents, the
REST API and the SDKs. They are deliberately explicit: unknown information is
represented as ``None`` / "unknown" rather than invented.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from nexus.shared.types import (
    Capability,
    ConnectionStatus,
    MessageRole,
    ProviderType,
    RoutingMode,
    TaskCategory,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Chat / generation contract
# --------------------------------------------------------------------------- #
class ToolSpec(BaseModel):
    """A tool exposed to a model (JSON-schema parameters)."""

    name: str
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ChatMessage(BaseModel):
    role: MessageRole
    content: str = ""
    name: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None


class GenerationRequest(BaseModel):
    """A single, provider-agnostic generation request."""

    model: str
    messages: list[ChatMessage] = Field(default_factory=list)
    system: str | None = None
    tools: list[ToolSpec] = Field(default_factory=list)
    temperature: float | None = None
    max_tokens: int | None = None
    response_format: Literal["text", "json"] = "text"
    stream: bool = False
    images: list[str] = Field(default_factory=list)  # URLs or data URIs
    timeout: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def required_capabilities(self) -> set[Capability]:
        caps: set[Capability] = {Capability.TEXT_GENERATION}
        if self.stream:
            caps.add(Capability.STREAMING)
        if self.tools:
            caps.add(Capability.TOOL_CALLING)
        if self.response_format == "json":
            caps.add(Capability.STRUCTURED_JSON)
        if self.images:
            caps.add(Capability.IMAGE_INPUT)
        return caps


class TokenUsage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None

    @property
    def total(self) -> int | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)


class GenerationResult(BaseModel):
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    model: str
    provider_id: str
    finish_reason: str | None = None
    latency_ms: float | None = None
    raw: dict[str, Any] | None = None


class StreamChunk(BaseModel):
    delta_text: str = ""
    tool_call_delta: dict[str, Any] | None = None
    done: bool = False
    usage: TokenUsage | None = None


# --------------------------------------------------------------------------- #
# Models & providers
# --------------------------------------------------------------------------- #
class ModelInfo(BaseModel):
    """A registry entry. Unknown fields stay ``None`` — never fabricated."""

    provider_id: str
    model_id: str
    display_name: str = ""
    provider_type: ProviderType
    context_window: int | None = None
    max_output_tokens: int | None = None
    capabilities: set[Capability] = Field(default_factory=set)
    input_price_per_1k: float | None = None  # USD per 1k input tokens
    output_price_per_1k: float | None = None  # USD per 1k output tokens
    is_local: bool = False
    available: bool = True
    user_preferred: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProviderConfig(BaseModel):
    """Non-secret provider metadata. Secrets live in the OS credential store."""

    id: str
    name: str
    provider_type: ProviderType
    base_url: str | None = None
    api_key_ref: str | None = None  # credential-store key, never the secret
    default_model: str | None = None
    enabled: bool = True
    is_local: bool = False
    timeout: float = 60.0
    custom_headers: dict[str, str] = Field(default_factory=dict)
    declared_capabilities: set[Capability] = Field(default_factory=set)
    models: list[str] = Field(default_factory=list)
    fallback_provider_ids: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class ConnectionTestResult(BaseModel):
    status: ConnectionStatus
    message: str = ""
    provider_id: str | None = None
    model_id: str | None = None
    latency_ms: float | None = None
    checked_at: datetime = Field(default_factory=_utcnow)
    details: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #
class TaskProfile(BaseModel):
    """Structured description of the work a model must perform."""

    category: TaskCategory = TaskCategory.GENERAL
    required_capabilities: set[Capability] = Field(default_factory=set)
    optional_capabilities: set[Capability] = Field(default_factory=set)
    estimated_context_tokens: int | None = None
    description: str = ""


class RoutingDecision(BaseModel):
    mode: RoutingMode
    model: ModelInfo
    reason: str
    candidates_considered: int = 0
    estimated_cost: float | None = None
    fallback_used: bool = False


# --------------------------------------------------------------------------- #
# Tasks, verification, usage
# --------------------------------------------------------------------------- #
class TaskRequest(BaseModel):
    goal: str
    category: TaskCategory = TaskCategory.GENERAL
    routing_mode: RoutingMode | None = None
    preferred_model: str | None = None  # "provider_id/model_id"
    project_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class VerificationRecord(BaseModel):
    check_name: str
    method: str
    status: str
    output: str = ""
    failure_reason: str | None = None
    timestamp: datetime = Field(default_factory=_utcnow)


class UsageRecord(BaseModel):
    provider_id: str
    model_id: str
    agent_role: str | None = None
    project_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    duration_ms: float | None = None
    estimated_cost: float | None = None
    error: bool = False
    retries: int = 0
    timestamp: datetime = Field(default_factory=_utcnow)
