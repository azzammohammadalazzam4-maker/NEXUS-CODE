"""Built-in tools: filesystem, search, terminal, git and test running."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from nexus.security.permissions import check_read, check_shell, check_write
from nexus.tools.base import Tool, ToolContext, ToolResult

_IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".mypy_cache", ".pytest_cache"}


def _resolve(ctx: ToolContext, path: str) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute() and ctx.project_root:
        candidate = Path(ctx.project_root) / candidate
    return candidate


class ReadFileTool(Tool):
    name = "read_file"
    description = "Read a text file from the project. Returns file contents."
    capability = "read"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Path relative to the project root."},
            "max_bytes": {"type": "integer", "description": "Maximum bytes to read."},
        },
        "required": ["path"],
    }

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        target = check_read(ctx.permissions, _resolve(ctx, arguments["path"]))
        if not target.exists():
            return ToolResult(name=self.name, ok=False, error=f"File not found: {target}")
        if target.is_dir():
            return ToolResult(name=self.name, ok=False, error=f"{target} is a directory, not a file.")
        limit = int(arguments.get("max_bytes") or 200_000)
        data = target.read_bytes()[:limit]
        return ToolResult(name=self.name, ok=True, output=data.decode("utf-8", errors="replace"))


class WriteFileTool(Tool):
    name = "write_file"
    description = "Create or overwrite a text file in the project."
    capability = "write"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Path relative to the project root."},
            "content": {"type": "string", "description": "Full file content."},
        },
        "required": ["path", "content"],
    }

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        target = check_write(ctx.permissions, _resolve(ctx, arguments["path"]))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(arguments["content"], encoding="utf-8")
        return ToolResult(name=self.name, ok=True, output=f"Wrote {len(arguments['content'])} chars to {target}")


class ListDirTool(Tool):
    name = "list_dir"
    description = "List the entries of a directory in the project."
    capability = "read"
    parameters = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "Directory path (default: project root)."}},
    }

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        target = check_read(ctx.permissions, _resolve(ctx, arguments.get("path") or "."))
        if not target.is_dir():
            return ToolResult(name=self.name, ok=False, error=f"Not a directory: {target}")
        entries = []
        for entry in sorted(target.iterdir()):
            suffix = "/" if entry.is_dir() else ""
            entries.append(f"{entry.name}{suffix}")
        return ToolResult(name=self.name, ok=True, output="\n".join(entries) or "(empty)")


class SearchTool(Tool):
    name = "search"
    description = "Search project files for a regular expression pattern."
    capability = "read"
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression to search for."},
            "path": {"type": "string", "description": "Sub-directory to search (default: project root)."},
            "max_results": {"type": "integer"},
        },
        "required": ["pattern"],
    }

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        root = check_read(ctx.permissions, _resolve(ctx, arguments.get("path") or "."))
        try:
            regex = re.compile(arguments["pattern"])
        except re.error as exc:
            return ToolResult(name=self.name, ok=False, error=f"Invalid pattern: {exc}")
        limit = int(arguments.get("max_results") or 100)
        matches: list[str] = []
        for file in root.rglob("*"):
            if len(matches) >= limit:
                break
            if not file.is_file() or any(part in _IGNORE_DIRS for part in file.parts):
                continue
            try:
                text = file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    matches.append(f"{file}:{lineno}: {line.strip()[:200]}")
                    if len(matches) >= limit:
                        break
        return ToolResult(name=self.name, ok=True, output="\n".join(matches) or "(no matches)")


class RunCommandTool(Tool):
    name = "run_command"
    description = "Run a shell command inside the project directory. Dangerous commands require approval."
    capability = "shell"
    timeout = 120.0
    parameters = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "Command to execute."},
            "timeout": {"type": "number", "description": "Timeout in seconds."},
        },
        "required": ["command"],
    }

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        command = arguments["command"]
        check_shell(ctx.permissions, command)
        timeout = float(arguments.get("timeout") or self.timeout)
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=ctx.project_root or None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            return ToolResult(name=self.name, ok=False, error=str(exc))
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return ToolResult(name=self.name, ok=False, error=f"Command timed out after {timeout}s")
        output = stdout.decode("utf-8", errors="replace")
        return ToolResult(
            name=self.name,
            ok=proc.returncode == 0,
            output=output[-8000:],
            error=None if proc.returncode == 0 else f"Exit code {proc.returncode}",
        )


class GitStatusTool(Tool):
    name = "git_status"
    description = "Show the Git working tree status for the project."
    capability = "git"
    parameters = {"type": "object", "properties": {}}

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        check_shell(ctx.permissions, "git status")
        proc = await asyncio.create_subprocess_shell(
            "git status --porcelain=v1 --branch",
            cwd=ctx.project_root or None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await proc.communicate()
        return ToolResult(name=self.name, ok=proc.returncode == 0, output=stdout.decode("utf-8", errors="replace"))


class GitDiffTool(Tool):
    name = "git_diff"
    description = "Show unstaged Git changes for the project."
    capability = "git"
    parameters = {"type": "object", "properties": {}}

    async def run(self, arguments: dict, ctx: ToolContext) -> ToolResult:
        check_shell(ctx.permissions, "git diff")
        proc = await asyncio.create_subprocess_shell(
            "git diff",
            cwd=ctx.project_root or None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await proc.communicate()
        return ToolResult(name=self.name, ok=proc.returncode == 0, output=stdout.decode("utf-8", errors="replace")[-8000:])
