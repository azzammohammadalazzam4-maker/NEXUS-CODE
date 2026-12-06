"""Security policy: endpoint validation, SSRF protection, local-only enforcement."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from nexus.shared.errors import EndpointNotAllowedError, LocalOnlyViolation

_LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}


def is_local_host(host: str) -> bool:
    if not host:
        return False
    h = host.lower().strip("[]")
    if h in _LOCAL_HOSTNAMES or h.endswith(".localhost") or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback
    except ValueError:
        return False


def _is_blocked_ip(host: str) -> bool:
    """Block requests to internal / non-routable address space (SSRF guard)."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Not a literal IP: resolve it to detect names pointing at internal IPs.
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            return False
        for info in infos:
            try:
                resolved = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if _blocked(resolved):
                return True
        return False
    return _blocked(ip)


def _blocked(ip: ipaddress._BaseAddress) -> bool:
    # Loopback is allowed (explicitly local); private/link-local/reserved are not.
    if ip.is_loopback:
        return False
    return bool(
        ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified
    )


def validate_endpoint(url: str, *, allow_internal: bool = False) -> str:
    """Validate and normalise a provider endpoint URL.

    * ``https`` is required for any non-local host (secure transport).
    * ``http`` is permitted only for local hosts (Ollama/llama.cpp).
    * Internal / private network targets are rejected unless ``allow_internal``.
    """
    if not url or not url.strip():
        raise EndpointNotAllowedError("Endpoint URL is empty.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise EndpointNotAllowedError(f"Unsupported URL scheme '{parsed.scheme}'.")
    host = parsed.hostname or ""
    if not host:
        raise EndpointNotAllowedError("Endpoint URL has no host component.")
    local = is_local_host(host)
    if parsed.scheme == "http" and not local:
        raise EndpointNotAllowedError(
            "Non-local endpoints must use HTTPS. Plain HTTP is allowed only for local servers."
        )
    if not allow_internal and not local and _is_blocked_ip(host):
        raise EndpointNotAllowedError(
            "Endpoint resolves to a private/internal address and is blocked to prevent SSRF.",
            details={"host": host},
        )
    return url.rstrip("/")


def enforce_local_only(is_local: bool, *, local_only: bool) -> None:
    """Raise if a cloud request is attempted while local-only mode is on."""
    if local_only and not is_local:
        raise LocalOnlyViolation(
            "Local-only mode is enabled; cloud provider requests are blocked. "
            "Disable local-only mode or use a local model."
        )


def source_sharing_allowed(*, local_only: bool, is_local: bool, allow_cloud: bool) -> bool:
    """Whether project source may be sent to the selected provider."""
    if is_local:
        return True
    return allow_cloud and not local_only
