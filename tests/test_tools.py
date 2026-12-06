"""Built-in tool tests: filesystem, search, shell and the tool runtime.

The tools are exercised through their public ``execute`` entry point (the same
path agents use) so validation, permission checks and error handling are all
covered. Every test runs against a temp project root.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from nexus.security.permissions import permission_set_for
from nexus.shared.types import ExecutionMode
from nexus.tools.base import ToolContext, ToolResult
from nexus.tools.builtin import (
    GitDiffTool,
    GitStatusTool,
    ListDirTool,
    ReadFileTool,
    RunCommandTool,
    SearchTool,
    WriteFileTool,
)
from nexus.tools.registry import ToolRuntime, default_tools


def _ctx(project_root: Path, mode: ExecutionMode = ExecutionMode.RESTRICTED) -> ToolContext:
    return ToolContext(
        project_root=str(project_root),
        permissions=permission_set_for(mode, project_root),
        agent_name="tester",
        task_id="task-1",
    )


# --------------------------------------------------------------------------- #
# read_file
# --------------------------------------------------------------------------- #
async def test_read_file_returns_contents(tmp_path: Path):
    (tmp_path / "hello.txt").write_text("nexus rocks", encoding="utf-8")
    result = await ReadFileTool().execute({"path": "hello.txt"}, _ctx(tmp_path))
    assert result.ok is True
    assert result.output == "nexus rocks"
    assert result.duration_ms is not None


async def test_read_file_missing_returns_error(tmp_path: Path):
    result = await ReadFileTool().execute({"path": "nope.txt"}, _ctx(tmp_path))
    assert result.ok is False
    assert "not found" in result.error.lower()


async def test_read_file_respects_max_bytes(tmp_path: Path):
    (tmp_path / "big.txt").write_text("abcdefghij", encoding="utf-8")
    result = await ReadFileTool().execute({"path": "big.txt", "max_bytes": 3}, _ctx(tmp_path))
    assert result.ok is True
    assert result.output == "abc"


async def test_read_file_directory_is_an_error(tmp_path: Path):
    (tmp_path / "sub").mkdir()
    result = await ReadFileTool().execute({"path": "sub"}, _ctx(tmp_path))
    assert result.ok is False
    assert "directory" in result.error.lower()


async def test_read_file_requires_path_argument(tmp_path: Path):
    result = await ReadFileTool().execute({}, _ctx(tmp_path))
    assert result.ok is False
    assert "missing" in result.error.lower()


# --------------------------------------------------------------------------- #
# write_file
# --------------------------------------------------------------------------- #
async def test_write_file_creates_nested_file(tmp_path: Path):
    result = await WriteFileTool().execute(
        {"path": "pkg/mod.txt", "content": "data"}, _ctx(tmp_path)
    )
    assert result.ok is True
    assert (tmp_path / "pkg" / "mod.txt").read_text(encoding="utf-8") == "data"


async def test_write_file_blocks_path_traversal(tmp_path: Path):
    result = await WriteFileTool().execute(
        {"path": "../escape.txt", "content": "x"}, _ctx(tmp_path)
    )
    assert result.ok is False
    assert not (tmp_path.parent / "escape.txt").exists()


async def test_write_file_denied_in_sandboxed_mode(tmp_path: Path):
    result = await WriteFileTool().execute(
        {"path": "out.txt", "content": "x"}, _ctx(tmp_path, ExecutionMode.SANDBOXED)
    )
    assert result.ok is False
    assert "disabled" in result.error.lower()


# --------------------------------------------------------------------------- #
# list_dir
# --------------------------------------------------------------------------- #
async def test_list_dir_lists_entries_with_dirs_marked(tmp_path: Path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    result = await ListDirTool().execute({}, _ctx(tmp_path))
    assert result.ok is True
    lines = result.output.splitlines()
    assert "a.txt" in lines
    assert "sub/" in lines


async def test_list_dir_empty_directory(tmp_path: Path):
    result = await ListDirTool().execute({}, _ctx(tmp_path))
    assert result.ok is True
    assert result.output == "(empty)"


async def test_list_dir_on_file_is_an_error(tmp_path: Path):
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    result = await ListDirTool().execute({"path": "f.txt"}, _ctx(tmp_path))
    assert result.ok is False
    assert "not a directory" in result.error.lower()


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
async def test_search_finds_matching_lines(tmp_path: Path):
    (tmp_path / "code.py").write_text("first\ntarget line\nlast\n", encoding="utf-8")
    result = await SearchTool().execute({"pattern": "target"}, _ctx(tmp_path))
    assert result.ok is True
    assert "target line" in result.output
    assert ":2:" in result.output


async def test_search_invalid_pattern_returns_error(tmp_path: Path):
    result = await SearchTool().execute({"pattern": "("}, _ctx(tmp_path))
    assert result.ok is False
    assert "invalid pattern" in result.error.lower()


async def test_search_no_matches(tmp_path: Path):
    (tmp_path / "code.py").write_text("nothing here\n", encoding="utf-8")
    result = await SearchTool().execute({"pattern": "zzz"}, _ctx(tmp_path))
    assert result.ok is True
    assert result.output == "(no matches)"


async def test_search_skips_ignored_directories(tmp_path: Path):
    node_modules = tmp_path / "node_modules"
    node_modules.mkdir()
    (node_modules / "junk.js").write_text("needle\n", encoding="utf-8")
    (tmp_path / "code.py").write_text("needle\n", encoding="utf-8")
    result = await SearchTool().execute({"pattern": "needle"}, _ctx(tmp_path))
    assert result.ok is True
    assert "junk.js" not in result.output
    assert "code.py" in result.output


# --------------------------------------------------------------------------- #
# run_command
# --------------------------------------------------------------------------- #
async def test_run_command_success(tmp_path: Path):
    result = await RunCommandTool().execute({"command": "echo nexus"}, _ctx(tmp_path))
    assert result.ok is True
    assert "nexus" in result.output


async def test_run_command_nonzero_exit_is_reported(tmp_path: Path):
    result = await RunCommandTool().execute({"command": "exit 1"}, _ctx(tmp_path))
    assert result.ok is False
    assert "Exit code" in (result.error or "")


async def test_run_command_dangerous_command_requires_approval(tmp_path: Path):
    result = await RunCommandTool().execute({"command": "rm -rf /"}, _ctx(tmp_path))
    assert result.ok is False
    assert "dangerous" in result.error.lower() or "approval" in result.error.lower()


async def test_run_command_shell_disabled_in_sandboxed_mode(tmp_path: Path):
    result = await RunCommandTool().execute({"command": "echo hi"}, _ctx(tmp_path, ExecutionMode.SANDBOXED))
    assert result.ok is False
    assert "disabled" in result.error.lower()


# --------------------------------------------------------------------------- #
# git tools
# --------------------------------------------------------------------------- #
pytestmark_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytestmark_git
async def test_git_status_and_diff_in_repository(tmp_path: Path):
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "file.txt").write_text("content\n", encoding="utf-8")

    status = await GitStatusTool().execute({}, _ctx(tmp_path))
    assert status.ok is True
    assert "##" in status.output

    diff = await GitDiffTool().execute({}, _ctx(tmp_path))
    assert diff.ok is True


# --------------------------------------------------------------------------- #
# ToolRuntime
# --------------------------------------------------------------------------- #
def test_runtime_registers_default_tools():
    rt = ToolRuntime()
    assert set(rt.names()) == {t.name for t in default_tools()}
    assert "read_file" in rt.names()
    assert rt.get("does_not_exist") is None


def test_runtime_specs_can_be_filtered():
    rt = ToolRuntime()
    specs = rt.specs(["read_file", "missing"])
    assert [s.name for s in specs] == ["read_file"]


async def test_runtime_unknown_tool_returns_error(tmp_path: Path):
    rt = ToolRuntime(project_root=str(tmp_path))
    result = await rt.execute("nope", {})
    assert result.ok is False
    assert "unknown tool" in result.error.lower()


async def test_runtime_denies_capability_in_sandboxed_mode(tmp_path: Path):
    rt = ToolRuntime(project_root=str(tmp_path), mode=ExecutionMode.SANDBOXED)
    result = await rt.execute("write_file", {"path": "x.txt", "content": "x"})
    assert result.ok is False
    assert "capability" in result.error.lower()


async def test_runtime_logs_execution_to_database(tmp_path: Path, runtime):
    (tmp_path / "f.txt").write_text("hi", encoding="utf-8")
    rt = ToolRuntime(project_root=str(tmp_path), db=runtime.db, events=runtime.events)

    result = await rt.execute("read_file", {"path": "f.txt"}, agent_name="coder", task_id="t1")
    assert result.ok is True

    rows = runtime.db.query("SELECT * FROM tool_executions WHERE tool_name = 'read_file'")
    assert len(rows) == 1
    assert rows[0]["agent_name"] == "coder"
    assert rows[0]["status"] == "ok"


async def test_runtime_publishes_tool_executed_event(tmp_path: Path, runtime):
    queue = runtime.events.subscribe()
    rt = ToolRuntime(project_root=str(tmp_path), db=runtime.db, events=runtime.events)

    await rt.execute("list_dir", {}, agent_name="coder", task_id="t1")
    event = queue.get_nowait()
    assert event.type == "tool.executed"
    assert event.data["tool"] == "list_dir"
    assert event.data["ok"] is True


async def test_tool_result_to_message():
    ok = ToolResult(name="read_file", ok=True, output="contents")
    assert ok.to_message() == "contents"
    bad = ToolResult(name="read_file", ok=False, error="boom")
    assert bad.to_message() == "ERROR: boom"
