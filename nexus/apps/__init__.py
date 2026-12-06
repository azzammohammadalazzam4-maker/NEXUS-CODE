"""User-facing applications: the CLI and the REST API.

The engine lives in the sibling packages; ``apps`` only translates user input
into engine calls and formats the output. No business logic is duplicated here.
"""

from __future__ import annotations

__all__ = ["cli", "api"]
