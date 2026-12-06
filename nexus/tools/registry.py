"""Tool registry and execution runtime.

The runtime is the only path through which agents execute tools, so permission
checks and execution logging are centralised here.
"""

from __future__ import annotations

from datetime import datetime, timezone

from nexus.core.db import Database
from nexus.core.events import Event
from nexus.core.logging_setup import get_logger
from nexus.security.permissions import permission_set_for
from nexus.shared.errors import PermissionDenied
from nexus.shared.schemas import ToolSpec
from nexus.shared.types import ExecutionMode
from nexus.tools.base import Tool, ToolContext, ToolResult
from nexus.tools.builtin import (
    GitDiffTool,
    GitStatusTool,
    ListDirTool,
    ReadFileTool,
    RunCommandTool,
    SearchTool,
    WriteFileTool,
)

log = get_logger("tools")

# Which permission a tool capability requires.
_CAPABILITY_FLAGS = {
    "read": "allow_read",
    "write": "allow_write",
    "shell": "allow_shell",
    "network": "allow_network",
    "git": "allow_git_write",
}


def default_tools() -> list[Tool]:
    return [
        ReadFileTool(),
        WriteFileTool(),
        ListDirTool(),
        SearchTool(),
        RunCommandTool(),
        GitStatusTool(),
        GitDiffTool(),
    ]


class ToolRuntime:
    def __init__(
        self,
        *,
        project_root: str | None = None,
        mode: ExecutionMode = ExecutionMode.RESTRICTED,
        db: Database | None = None,
        events=None,
    ) -> None:
        self.project_root = project_root
        self.db = db
        self.events = events
        self.permissions = permission_set_for(mode, None)
        self._tools: dict[str, Tool] = {}
        for tool in default_tools():
            self.register(tool)

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def specs(self, tool_names: list[str] | None = None) -> list[ToolSpec]:
        if tool_names is None:
            selected = self._tools.values()
        else:
            selected = [self._tools[n] for n in tool_names if n in self._tools]
        return [t.spec() for t in selected]

    def _check_capability(self, tool: Tool) -> None:
        flag = _CAPABILITY_FLAGS.get(tool.capability, "allow_read")
        if not getattr(self.permissions, flag, True):
            raise PermissionDenied(
                f"Tool '{tool.name}' requires the '{tool.capability}' capability, "
                f"which is disabled in {self.permissions.mode.value} mode."
            )

    async def execute(
        self,
        name: str,
        arguments: dict,
        *,
        agent_name: str | None = None,
        task_id: str | None = None,
    ) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(name=name, ok=False, error=f"Unknown tool '{name}'.")
        ctx = ToolContext(
            project_root=self.project_root,
            permissions=self.permissions,
            agent_name=agent_name,
            task_id=task_id,
        )
        try:
            self._check_capability(tool)
        except PermissionDenied as exc:
            result = ToolResult(name=name, ok=False, error=str(exc))
            self._log(name, arguments, result, agent_name, task_id)
            return result
        result = await tool.execute(arguments, ctx)
        self._log(name, arguments, result, agent_name, task_id)
        if self.events:
            self.events.publish(
                Event(
                    type="tool.executed",
                    data={"tool": name, "ok": result.ok, "agent": agent_name},
                    task_id=task_id,
                )
            )
        return result

    def _log(
        self, name: str, arguments: dict, result: ToolResult, agent_name: str | None, task_id: str | None
    ) -> None:
        log.info("tool=%s agent=%s ok=%s", name, agent_name, result.ok)
        if not self.db:
            return
        from nexus.core.db import json_dumps
        import uuid

        self.db.execute(
            """INSERT INTO tool_executions
               (id, task_id, agent_name, tool_name, arguments_json, status, output, error, duration_ms, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                str(uuid.uuid4()),
                task_id,
                agent_name,
                name,
                json_dumps(arguments),
                "ok" if result.ok else "error",
                (result.output or "")[:4000],
                result.error,
                result.duration_ms,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
