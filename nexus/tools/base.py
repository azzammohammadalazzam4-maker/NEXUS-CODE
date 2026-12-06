"""Tool contract.

Every tool declares a name, description, JSON-schema parameters, the permission
capability it needs, a timeout and an execution handler. Tools validate their
arguments and never perform hidden side effects.
"""

from __future__ import annotations

import inspect
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from nexus.shared.schemas import ToolSpec


@dataclass
class ToolResult:
    name: str
    ok: bool
    output: str = ""
    error: str | None = None
    duration_ms: float | None = None

    def to_message(self) -> str:
        if self.ok:
            return self.output
        return f"ERROR: {self.error or 'tool failed'}"


class Tool(ABC):
    name: str
    description: str = ""
    parameters: dict[str, Any] = {"type": "object", "properties": {}}
    capability: str = "read"  # read | write | shell | network | git
    timeout: float = 30.0

    def spec(self) -> ToolSpec:
        return ToolSpec(name=self.name, description=self.description, parameters=self.parameters)

    def validate(self, arguments: dict[str, Any]) -> dict[str, Any]:
        required = self.parameters.get("required", [])
        missing = [key for key in required if key not in arguments]
        if missing:
            raise ValueError(f"Missing required arguments: {', '.join(missing)}")
        return arguments

    @abstractmethod
    async def run(self, arguments: dict[str, Any], ctx: "ToolContext") -> ToolResult: ...

    async def execute(self, arguments: dict[str, Any], ctx: "ToolContext") -> ToolResult:
        start = time.perf_counter()

        def elapsed() -> float:
            return round((time.perf_counter() - start) * 1000, 2)

        try:
            self.validate(arguments)
            result = await self.run(arguments, ctx)
            result.name = self.name
            result.duration_ms = result.duration_ms or elapsed()
            return result
        except Exception as exc:  # noqa: BLE001 - tools return errors, never crash the loop
            return ToolResult(name=self.name, ok=False, error=str(exc), duration_ms=elapsed())


@dataclass
class ToolContext:
    """Everything a tool needs about the current execution."""

    project_root: str | None = None
    permissions: Any = None  # nexus.security.permissions.PermissionSet
    agent_name: str | None = None
    task_id: str | None = None
