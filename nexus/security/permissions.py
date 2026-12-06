"""Path scoping, command safety and permission profiles for safe execution.

NEXUS modifies real files and runs real commands, so every action passes through
an explicit permission profile derived from the configured execution mode:

* ``TRUSTED``    - broad access, still blocks obviously destructive commands.
* ``RESTRICTED`` - project-scoped file access, no interactive/installing commands
                   without approval (the default).
* ``SANDBOXED``  - read-only filesystem + no shell (used when a container sandbox
                   is available and requested).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from nexus.shared.errors import PermissionDenied
from nexus.shared.types import ExecutionMode

# Commands that always require explicit user approval, regardless of mode.
DANGEROUS_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\brm\s+-(?=[a-z]*r)(?=[a-z]*f)[a-z]*\s+/(\s|$)"),  # rm -rf /
    re.compile(r"\brm\s+-rf\s+[~]"),  # rm -rf ~
    re.compile(r":\(\)\s*\{\s*:\|:&\s*\}\s*;:"),  # fork bomb
    re.compile(r"\b(mkfs|fdisk|dd)\b.*\bof=/dev/"),  # disk overwrite
    re.compile(r"\bshutdown\b|\breboot\b|\bhalt\b"),
    re.compile(r"\bcurl\b[^|]*\|\s*(ba|z|fi)?sh\b"),  # curl | sh
    re.compile(r"\bwget\b[^|]*\|\s*(ba|z|fi)?sh\b"),
    re.compile(r"\b(chmod|chown)\s+-R\s+.*\s+/\s*$"),
    re.compile(r"\bgit\s+push\b.*\s--force"),
    re.compile(r"\bnpm\s+install\s+-g\b|\bpip\s+install\b.*(?<!-)-g\b"),
    re.compile(r"\breg\s+delete\b|\bformat\s+[a-z]:", re.IGNORECASE),  # windows destructive
    re.compile(r"\bdel\s+/[sfq]\b", re.IGNORECASE),
]

# Commands that are read-only / safe by default.
SAFE_COMMAND_PREFIXES = (
    "ls", "dir", "cat", "type", "head", "tail", "pwd", "echo", "git status",
    "git diff", "git log", "git branch", "node --version", "python --version",
    "npm --version", "which", "where", "wc",
)


@dataclass
class PermissionSet:
    mode: ExecutionMode
    allow_read: bool = True
    allow_write: bool = True
    allow_shell: bool = True
    allow_network: bool = True
    allow_git_write: bool = True
    require_approval_for_dangerous: bool = True
    fs_scope: Path | None = None  # when set, writes must stay under this root
    extra: dict = field(default_factory=dict)


def permission_set_for(mode: ExecutionMode, project_root: Path | None = None) -> PermissionSet:
    scope = project_root.resolve() if project_root else None
    if mode == ExecutionMode.TRUSTED:
        return PermissionSet(mode=mode, fs_scope=None)
    if mode == ExecutionMode.SANDBOXED:
        return PermissionSet(
            mode=mode, allow_read=True, allow_write=False, allow_shell=False,
            allow_network=False, allow_git_write=False, fs_scope=scope,
        )
    # RESTRICTED (default)
    return PermissionSet(mode=mode, fs_scope=scope)


def is_dangerous_command(command: str) -> str | None:
    """Return the matched dangerous pattern's text, or ``None`` if safe."""
    for pattern in DANGEROUS_PATTERNS:
        if pattern.search(command):
            return pattern.pattern
    return None


def command_is_safe(command: str) -> bool:
    stripped = command.strip()
    return any(stripped.startswith(p) for p in SAFE_COMMAND_PREFIXES)


def ensure_path_in_scope(path: Path, perms: PermissionSet) -> Path:
    """Resolve ``path`` and ensure it is inside the allowed scope.

    Prevents path traversal (``../``) escaping the project boundary.
    """
    resolved = Path(path).resolve()
    if perms.fs_scope is not None:
        try:
            resolved.relative_to(perms.fs_scope)
        except ValueError as exc:
            raise PermissionDenied(
                f"Path '{resolved}' is outside the permitted scope '{perms.fs_scope}'."
            ) from exc
    return resolved


def check_write(perms: PermissionSet, path: Path) -> Path:
    if not perms.allow_write:
        raise PermissionDenied(f"Write access is disabled in {perms.mode.value} mode.")
    return ensure_path_in_scope(path, perms)


def check_read(perms: PermissionSet, path: Path) -> Path:
    if not perms.allow_read:
        raise PermissionDenied(f"Read access is disabled in {perms.mode.value} mode.")
    return ensure_path_in_scope(path, perms)


def check_shell(perms: PermissionSet, command: str) -> None:
    if not perms.allow_shell:
        raise PermissionDenied(f"Shell execution is disabled in {perms.mode.value} mode.")
    if perms.require_approval_for_dangerous and is_dangerous_command(command):
        raise PermissionDenied(
            "This command is classified as dangerous and requires explicit user approval.",
            details={"command": command},
        )
