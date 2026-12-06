"""Request/response models for the REST API.

These are deliberately separate from the engine schemas: the API contract is a
stable public surface, while the engine schemas may evolve internally.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from nexus.shared.types import ExecutionMode, RoutingMode, TaskCategory


class MessageIn(BaseModel):
    role: Literal["system", "user", "assistant", "tool"] = "user"
    content: str = ""
    name: str | None = None
    tool_call_id: str | None = None


class ToolSpecIn(BaseModel):
    name: str
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)


class ProjectCreateRequest(BaseModel):
    id: str | None = None
    name: str
    root_path: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class SessionCreateRequest(BaseModel):
    project_id: str | None = None
    title: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProviderCreateRequest(BaseModel):
    id: str
    name: str | None = None
    provider_type: str
    base_url: str | None = None
    api_key: str | None = None
    default_model: str | None = None
    is_local: bool = False
    timeout: float = 60.0
    custom_headers: dict[str, str] = Field(default_factory=dict)
    declared_capabilities: list[str] = Field(default_factory=list)
    fallback_provider_ids: list[str] = Field(default_factory=list)


class ProviderPatchRequest(BaseModel):
    enabled: bool | None = None


class GenerateRequest(BaseModel):
    messages: list[MessageIn]
    system: str | None = None
    tools: list[ToolSpecIn] = Field(default_factory=list)
    temperature: float | None = None
    max_tokens: int | None = None
    response_format: Literal["text", "json"] = "text"
    routing_mode: RoutingMode | None = None
    preferred_model: str | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    category: TaskCategory = TaskCategory.GENERAL
    project_id: str | None = None


class GenerateResponse(BaseModel):
    text: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    model: str
    provider_id: str
    reason: str = ""
    latency_ms: float | None = None


class RoutingDecisionRequest(BaseModel):
    category: TaskCategory = TaskCategory.GENERAL
    required_capabilities: list[str] = Field(default_factory=list)
    estimated_context_tokens: int | None = None
    routing_mode: RoutingMode | None = None
    preferred_model: str | None = None


class TaskRunRequest(BaseModel):
    goal: str
    project_root: str | None = None
    routing_mode: RoutingMode | None = None
    preferred_model: str | None = None
    execution_mode: ExecutionMode | None = None
    concurrency: int | None = None
    verify_command: str | None = None
    project_id: str | None = None
    run_id: str | None = None


class AgentPreferenceRequest(BaseModel):
    policy: str = "automatic"
    model: str | None = None
    routing_mode: str | None = None


class MemoryRequest(BaseModel):
    project_id: str
    category: str
    key: str
    value: str
    importance: float = 0.5
    metadata: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: str
    code: str
    details: dict[str, Any] = Field(default_factory=dict)
