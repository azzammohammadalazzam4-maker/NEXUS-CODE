"""The single provider contract and shared HTTP behaviour.

Every provider adapter translates this contract to a provider's real API. The
engine only ever sees ``GenerationRequest`` / ``GenerationResult`` — never
provider-specific HTTP details. All network errors are translated into the
``nexus.shared.errors`` hierarchy so the router and fallback logic can reason
about retryability uniformly.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import AsyncIterator

import httpx

from nexus.security.policy import validate_endpoint
from nexus.shared.errors import (
    ModelNotFoundError,
    ProviderAuthError,
    ProviderError,
    ProviderNetworkError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from nexus.shared.schemas import (
    ChatMessage,
    ConnectionTestResult,
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    ProviderConfig,
    StreamChunk,
)
from nexus.shared.types import ConnectionStatus, ProviderType


def translate_http_error(exc: Exception) -> ProviderError:
    """Map an httpx/OS exception to a domain error with a retryable flag."""
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeoutError(f"Request timed out: {exc}")
    if isinstance(exc, httpx.ConnectError):
        return ProviderNetworkError(f"Could not connect to provider: {exc}")
    if isinstance(exc, httpx.HTTPError):
        return ProviderNetworkError(f"HTTP transport error: {exc}")
    return ProviderError(str(exc), retryable=False)


def raise_for_response(resp: httpx.Response) -> None:
    """Raise a provider error for non-2xx responses (no silent failures)."""
    if resp.is_success:
        return
    status = resp.status_code
    body = _safe_body(resp)
    if status in (401, 403):
        raise ProviderAuthError(f"Authentication failed ({status}): {body}")
    if status == 429:
        raise ProviderRateLimitError(f"Rate limited ({status}): {body}")
    if status == 404:
        raise ModelNotFoundError(f"Model or endpoint not found ({status}): {body}")
    if status == 400 and "model" in body.lower():
        raise ModelNotFoundError(f"Model not found ({status}): {body}")
    if status >= 500:
        raise ProviderError(f"Provider server error ({status}): {body}", retryable=True)
    raise ProviderError(f"Provider request failed ({status}): {body}", retryable=False)


def _safe_body(resp: httpx.Response) -> str:
    try:
        text = resp.text
    except Exception:  # noqa: BLE001
        return "<unreadable body>"
    return text[:500]


class ProviderAdapter(ABC):
    """Base class for all provider adapters."""

    provider_type: ProviderType

    def __init__(
        self,
        config: ProviderConfig,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self.api_key = api_key
        self._client = client
        self._owns_client = client is None

    # -- HTTP plumbing ---------------------------------------------------- #
    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.config.timeout))
        return self._client

    def base_url(self) -> str:
        if not self.config.base_url:
            raise ProviderError(f"Provider '{self.config.id}' has no base URL configured.")
        return validate_endpoint(
            self.config.base_url, allow_internal=self.config.is_local
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        headers.update(self.config.custom_headers)
        return headers

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- contract --------------------------------------------------------- #
    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Return the models this provider exposes (real discovery)."""

    @abstractmethod
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        """Perform a (non-streaming) generation."""

    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]:
        """Default streaming: fall back to a single non-streaming result.

        Adapters that support real streaming override this.
        """
        result = await self.generate(req)
        yield StreamChunk(delta_text=result.text, done=True, usage=result.usage)
        return  # pragma: no cover

    # -- connection testing ---------------------------------------------- #
    async def test_connection(self, model_id: str | None = None) -> ConnectionTestResult:
        """Send a real, minimal request. Never reports fake success."""
        start = time.perf_counter()

        def latency() -> float:
            return round((time.perf_counter() - start) * 1000, 2)

        try:
            models = await self.list_models()
        except ProviderError as exc:
            return self._error_result(exc, latency())
        except Exception as exc:  # noqa: BLE001
            return self._error_result(translate_http_error(exc), latency())

        target = model_id or self.config.default_model
        if not target and models:
            target = models[0].model_id
        if not target:
            return ConnectionTestResult(
                status=ConnectionStatus.MODEL_NOT_FOUND,
                message="Connected, but the provider reported no models.",
                provider_id=self.config.id,
                latency_ms=latency(),
            )

        try:
            await self.generate(
                GenerationRequest(
                    model=target,
                    messages=[ChatMessage(role="user", content="ping")],
                    max_tokens=1,
                    timeout=min(self.config.timeout, 30.0),
                )
            )
        except ProviderError as exc:
            return self._error_result(exc, latency())
        except Exception as exc:  # noqa: BLE001
            return self._error_result(translate_http_error(exc), latency())

        return ConnectionTestResult(
            status=ConnectionStatus.CONNECTED,
            message="Connection verified with a real request.",
            provider_id=self.config.id,
            model_id=target,
            latency_ms=latency(),
            details={"models_discovered": len(models)},
        )

    def _error_result(self, exc: ProviderError, latency_ms: float) -> ConnectionTestResult:
        status = _ERROR_STATUS.get(type(exc), ConnectionStatus.UNKNOWN_ERROR)
        return ConnectionTestResult(
            status=status,
            message=exc.message,
            provider_id=self.config.id,
            latency_ms=latency_ms,
        )

    # -- helpers for subclasses ------------------------------------------- #
    def _is_local(self) -> bool:
        return self.config.is_local


_ERROR_STATUS: dict[type, ConnectionStatus] = {
    ProviderAuthError: ConnectionStatus.AUTH_FAILED,
    ProviderRateLimitError: ConnectionStatus.RATE_LIMITED,
    ProviderTimeoutError: ConnectionStatus.TIMEOUT,
    ProviderNetworkError: ConnectionStatus.NETWORK_ERROR,
    ModelNotFoundError: ConnectionStatus.MODEL_NOT_FOUND,
}
