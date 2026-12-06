"""Tool system: built-in, permission-aware tools available to agents."""

from nexus.tools.base import Tool, ToolResult
from nexus.tools.registry import ToolRuntime, default_tools

__all__ = ["Tool", "ToolResult", "ToolRuntime", "default_tools"]
