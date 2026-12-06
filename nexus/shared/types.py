"""Enumerations shared across the whole platform.

These are intentionally small and serialisation-friendly (``str`` enums) so they
can flow through JSON, the REST API, the SDKs and SQLite without custom codecs.
"""

from __future__ import annotations

from enum import Enum


class StrEnum(str, Enum):
    """A ``str`` enum that serialises to its value (py3.11 compatible)."""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


class Capability(StrEnum):
    """A feature a model may or may not support.

    The router never assumes a capability is present; providers must declare the
    capabilities they genuinely support.
    """

    TEXT_GENERATION = "text_generation"
    STREAMING = "streaming"
    TOOL_CALLING = "tool_calling"
    STRUCTURED_JSON = "structured_json"
    IMAGE_INPUT = "image_input"
    LONG_CONTEXT = "long_context"
    EMBEDDINGS = "embeddings"


class ProviderType(StrEnum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    OLLAMA = "ollama"
    LLAMA_CPP = "llama_cpp"
    CUSTOM_OPENAI = "custom_openai"


class ConnectionStatus(StrEnum):
    """Outcome of a real connection test (never fabricated)."""

    CONNECTED = "connected"
    AUTH_FAILED = "authentication_failed"
    INVALID_ENDPOINT = "invalid_endpoint"
    MODEL_NOT_FOUND = "model_not_found"
    RATE_LIMITED = "rate_limited"
    NETWORK_ERROR = "network_error"
    TIMEOUT = "timeout"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    UNKNOWN_ERROR = "unknown_error"
    UNTESTED = "untested"


class RoutingMode(StrEnum):
    AUTOMATIC = "automatic"
    BEST_QUALITY = "best_quality"
    FASTEST = "fastest"
    LOWEST_COST = "lowest_cost"
    LOCAL_ONLY = "local_only"
    CLOUD_ONLY = "cloud_only"
    MANUAL = "manual"


class TaskCategory(StrEnum):
    CODE_GENERATION = "code_generation"
    CODE_ANALYSIS = "code_analysis"
    DEBUGGING = "debugging"
    REFACTORING = "refactoring"
    PLANNING = "planning"
    TEST_GENERATION = "test_generation"
    TOOL_USAGE = "tool_usage"
    STRUCTURED_OUTPUT = "structured_output"
    LONG_CONTEXT = "long_context"
    DOCUMENTATION = "documentation"
    REVIEW = "review"
    GENERAL = "general"


class AgentRole(StrEnum):
    ARCHITECT = "architect"
    PLANNER = "planner"
    DEVELOPER = "developer"
    RESEARCHER = "researcher"
    DEBUGGER = "debugger"
    TESTER = "tester"
    REVIEWER = "reviewer"
    DOCUMENTATION = "documentation"
    INTEGRATION = "integration"


class MessageRole(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class TaskStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class VerificationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    NOT_APPLICABLE = "not_applicable"
    NOT_VERIFIED = "not_verified"


class ExecutionMode(StrEnum):
    """Permission profile for the execution environment."""

    TRUSTED = "trusted"
    RESTRICTED = "restricted"
    SANDBOXED = "sandboxed"


class AgentModelPolicy(StrEnum):
    """How an agent chooses a model."""

    AUTOMATIC = "automatic"
    PINNED = "pinned"
