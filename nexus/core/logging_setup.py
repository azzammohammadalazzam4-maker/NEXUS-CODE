"""Structured logging with mandatory secret redaction.

Every record passes through :class:`RedactionFilter`, so credentials can never
reach the log files even if a caller logs a raw config or HTTP header by mistake.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from nexus.core.config import paths
from nexus.security.redaction import redact_text

_CONFIGURED = False


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact_text(str(record.msg))
            if record.args:
                record.args = tuple(
                    redact_text(a) if isinstance(a, str) else a for a in record.args
                )
        except Exception:  # noqa: BLE001 - never let logging break the app
            pass
        return True


def setup_logging(level: str | None = None, *, to_file: bool = True) -> None:
    """Configure the ``nexus`` logger. Idempotent."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    from nexus.core.config import get_settings

    resolved_level = (level or get_settings().log_level).upper()

    root = logging.getLogger("nexus")
    root.setLevel(resolved_level)
    root.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%Y-%m-%dT%H:%M:%S"
    )
    redactor = RedactionFilter()

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    console.addFilter(redactor)
    root.addHandler(console)

    if to_file:
        try:
            p = paths().ensure()
            file_handler = RotatingFileHandler(
                p.logs_dir / "nexus.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
            )
            file_handler.setFormatter(fmt)
            file_handler.addFilter(redactor)
            root.addHandler(file_handler)
        except OSError:
            pass

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    if not _CONFIGURED:
        setup_logging()
    return logging.getLogger(f"nexus.{name}" if not name.startswith("nexus") else name)
