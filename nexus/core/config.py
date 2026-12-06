"""Configuration and filesystem layout.

All persistent state lives under ``NEXUS_HOME`` (default ``~/.nexus``) so the
platform works without administrative rights and never writes secrets into the
repository. Environment variables override the on-disk configuration file.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nexus.shared.types import ExecutionMode

_DEFAULT_HOME = Path.home() / ".nexus"


@dataclass(frozen=True)
class Paths:
    home: Path
    db_path: Path
    logs_dir: Path
    cache_dir: Path
    plugins_dir: Path
    config_file: Path

    @classmethod
    def resolve(cls, home: Path | None = None) -> "Paths":
        base = Path(home) if home else Path(os.environ.get("NEXUS_HOME", str(_DEFAULT_HOME)))
        return cls(
            home=base,
            db_path=base / "nexus.db",
            logs_dir=base / "logs",
            cache_dir=base / "cache",
            plugins_dir=base / "plugins",
            config_file=base / "config.json",
        )

    def ensure(self) -> "Paths":
        for directory in (self.home, self.logs_dir, self.cache_dir, self.plugins_dir):
            directory.mkdir(parents=True, exist_ok=True)
        return self


# Process-wide resolved paths (overridable in tests via set_home()).
_paths = Paths.resolve()


def paths() -> Paths:
    """Return the active :class:`Paths` (directory is created lazily)."""
    return _paths


def set_home(home: Path | str) -> Paths:
    """Point NEXUS at a different home directory (used by tests)."""
    global _paths
    _paths = Paths.resolve(Path(home))
    return _paths


@dataclass
class Settings:
    """Runtime settings resolved from config file + environment variables."""

    execution_mode: ExecutionMode = ExecutionMode.RESTRICTED
    log_level: str = "INFO"
    default_routing_mode: str = "automatic"
    allow_cloud_providers: bool = True
    local_only: bool = False
    api_token: str | None = None
    max_retries: int = 3
    request_timeout: float = 60.0
    agent_concurrency: int = 2
    telemetry_enabled: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, config_file: Path | None = None) -> "Settings":
        data: dict[str, Any] = {}
        cf = config_file or paths().config_file
        if cf.exists():
            try:
                data = json.loads(cf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}

        def pick(env: str, key: str, default: Any) -> Any:
            return os.environ.get(env, data.get(key, default))

        mode = str(pick("NEXUS_EXECUTION_MODE", "execution_mode", "restricted")).lower()
        try:
            execution_mode = ExecutionMode(mode)
        except ValueError:
            execution_mode = ExecutionMode.RESTRICTED

        return cls(
            execution_mode=execution_mode,
            log_level=str(pick("NEXUS_LOG_LEVEL", "log_level", "INFO")).upper(),
            default_routing_mode=str(pick("NEXUS_ROUTING_MODE", "default_routing_mode", "automatic")),
            allow_cloud_providers=bool(pick("NEXUS_ALLOW_CLOUD", "allow_cloud_providers", True)),
            local_only=bool(pick("NEXUS_LOCAL_ONLY", "local_only", False)),
            api_token=pick("NEXUS_API_TOKEN", "api_token", None),
            max_retries=int(pick("NEXUS_MAX_RETRIES", "max_retries", 3)),
            request_timeout=float(pick("NEXUS_REQUEST_TIMEOUT", "request_timeout", 60.0)),
            agent_concurrency=int(pick("NEXUS_AGENT_CONCURRENCY", "agent_concurrency", 2)),
            telemetry_enabled=bool(pick("NEXUS_TELEMETRY", "telemetry_enabled", False)),
            extra={k: v for k, v in data.items() if k not in cls.__dataclass_fields__},
        )


_settings: Settings | None = None


def get_settings(reload: bool = False) -> Settings:
    global _settings
    if _settings is None or reload:
        _settings = Settings.load()
    return _settings
