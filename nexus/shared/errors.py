"""Error hierarchy for NEXUS CODE.

Errors carry a machine-readable ``code`` so the CLI, API and agents can react
programmatically while humans get a clear message.
"""

from __future__ import annotations


class NexusError(Exception):
    """Base class for all NEXUS errors."""

    code = "nexus_error"
    http_status = 500

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ConfigError(NexusError):
    code = "config_error"
    http_status = 400


class ValidationError(NexusError):
    code = "validation_error"
    http_status = 422


class SecretStoreError(NexusError):
    code = "secret_store_error"
    http_status = 500


class ProviderError(NexusError):
    """A provider call failed. Retryability guides fallback/backoff."""

    code = "provider_error"
    http_status = 502
    retryable = False

    def __init__(self, message: str, *, retryable: bool | None = None, details: dict | None = None) -> None:
        super().__init__(message, details=details)
        if retryable is not None:
            self.retryable = retryable


class ProviderAuthError(ProviderError):
    code = "provider_auth_error"
    http_status = 401
    retryable = False


class ProviderRateLimitError(ProviderError):
    code = "provider_rate_limited"
    http_status = 429
    retryable = True


class ProviderTimeoutError(ProviderError):
    code = "provider_timeout"
    http_status = 504
    retryable = True


class ProviderNetworkError(ProviderError):
    code = "provider_network_error"
    http_status = 502
    retryable = True


class ModelNotFoundError(ProviderError):
    code = "model_not_found"
    http_status = 404
    retryable = False


class UnsupportedCapabilityError(NexusError):
    code = "unsupported_capability"
    http_status = 400


class EndpointNotAllowedError(NexusError):
    """Raised when a custom endpoint targets a disallowed (e.g. internal) host."""

    code = "endpoint_not_allowed"
    http_status = 400


class LocalOnlyViolation(NexusError):
    """Raised when local-only mode would require contacting a cloud provider."""

    code = "local_only_violation"
    http_status = 403


class PermissionDenied(NexusError):
    code = "permission_denied"
    http_status = 403


class NotFoundError(NexusError):
    code = "not_found"
    http_status = 404


class StorageError(NexusError):
    code = "storage_error"
    http_status = 500
