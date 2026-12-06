"""REST API (FastAPI).

Exposes the engine over HTTP with Bearer authentication and Server-Sent Events
for live progress. The API is a thin transport over :class:`nexus.core.runtime.Runtime`.
"""

from __future__ import annotations

__all__ = ["main", "schemas"]
