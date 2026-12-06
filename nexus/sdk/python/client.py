"""Async Python client for the NEXUS CODE REST API.

Usage::

    from nexus.sdk.python import NexusClient

    async with NexusClient("http://127.0.0.1:8765", token="...") as client:
        print(await client.health())
        result = await client.generate([{"role": "user", "content": "hello"}])
        print(result["text"])

The client raises :class:`NexusAPIError` for non-2xx responses, preserving the
server error ``code`` so callers can branch on it.
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx


class NexusAPIError(Exception):
    """Raised for a non-2xx API response."""

    def __init__(self, status_code: int, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(f"[{status_code} {code}] {message}")
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class NexusClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8765",
        *,
        token: str | None = None,
        timeout: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout

    # -- lifecycle -------------------------------------------------------- #
    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def __aenter__(self) -> "NexusClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- plumbing --------------------------------------------------------- #
    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _request(self, method: str, path: str, **kwargs) -> Any:
        resp = await self.client.request(
            method, f"{self.base_url}{path}", headers=self._headers(), **kwargs
        )
        if resp.status_code >= 400:
            self._raise(resp)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    @staticmethod
    def _raise(resp: httpx.Response) -> None:
        try:
            body = resp.json()
            detail = body.get("detail", body)
            if isinstance(detail, dict):
                code = detail.get("code", "http_error")
                message = detail.get("error", resp.text)
                details = detail.get("details", {})
            else:
                code, message, details = "http_error", str(detail), {}
            raise NexusAPIError(resp.status_code, code, message, details)
        except NexusAPIError:
            raise
        except Exception:  # noqa: BLE001 - non-JSON error body
            raise NexusAPIError(resp.status_code, "http_error", resp.text[:500])

    # -- meta ------------------------------------------------------------- #
    async def health(self) -> dict:
        return await self._request("GET", "/health")

    async def version(self) -> dict:
        return await self._request("GET", "/version")

    # -- projects --------------------------------------------------------- #
    async def create_project(self, name: str, **options: Any) -> dict:
        return await self._request("POST", "/projects", json={"name": name, **options})

    async def list_projects(self) -> list[dict]:
        return await self._request("GET", "/projects")

    async def get_project(self, project_id: str) -> dict:
        return await self._request("GET", f"/projects/{project_id}")

    async def delete_project(self, project_id: str) -> dict:
        return await self._request("DELETE", f"/projects/{project_id}")

    # -- sessions --------------------------------------------------------- #
    async def create_session(self, **options: Any) -> dict:
        return await self._request("POST", "/sessions", json=options)

    async def list_sessions(self, project_id: str | None = None) -> list[dict]:
        params = {"project_id": project_id} if project_id else None
        return await self._request("GET", "/sessions", params=params)

    async def get_session(self, session_id: str) -> dict:
        return await self._request("GET", f"/sessions/{session_id}")

    # -- providers -------------------------------------------------------- #
    async def list_providers(self) -> list[dict]:
        return await self._request("GET", "/providers")

    async def add_provider(self, **config: Any) -> dict:
        return await self._request("POST", "/providers", json=config)

    async def set_provider_enabled(self, provider_id: str, enabled: bool) -> dict:
        return await self._request("PATCH", f"/providers/{provider_id}", json={"enabled": enabled})

    async def delete_provider(self, provider_id: str) -> None:
        await self._request("DELETE", f"/providers/{provider_id}")

    async def test_provider(self, provider_id: str, model: str | None = None) -> dict:
        params = {"model": model} if model else None
        return await self._request("POST", f"/providers/{provider_id}/test", params=params)

    async def refresh_models(self, provider_id: str) -> dict:
        return await self._request("POST", f"/providers/{provider_id}/models/refresh")

    # -- models ----------------------------------------------------------- #
    async def list_models(self, provider_id: str | None = None) -> list[dict]:
        params = {"provider_id": provider_id} if provider_id else None
        return await self._request("GET", "/models", params=params)

    async def prefer_model(self, provider_id: str, model_id: str, preferred: bool = True) -> dict:
        return await self._request(
            "POST", f"/models/{provider_id}/{model_id}/prefer", params={"preferred": preferred}
        )

    # -- routing / generation --------------------------------------------- #
    async def routing_decision(self, **profile: Any) -> dict:
        return await self._request("POST", "/routing/decision", json=profile)

    async def generate(self, messages: list[dict], **options: Any) -> dict:
        payload = {"messages": messages, **options}
        return await self._request("POST", "/generate", json=payload)

    async def run_task(self, goal: str, **options: Any) -> dict:
        return await self._request("POST", "/tasks", json={"goal": goal, **options})

    async def list_tasks(self, project_id: str | None = None, status: str | None = None) -> list[dict]:
        params: dict[str, str] = {}
        if project_id:
            params["project_id"] = project_id
        if status:
            params["status"] = status
        return await self._request("GET", "/tasks", params=params or None)

    async def get_task(self, task_id: str) -> dict:
        return await self._request("GET", f"/tasks/{task_id}")

    async def cancel_task(self, run_id: str) -> dict:
        return await self._request("POST", f"/tasks/{run_id}/cancel")

    # -- agents ----------------------------------------------------------- #
    async def list_agents(self) -> list[dict]:
        return await self._request("GET", "/agents")

    async def set_agent_model(self, role: str, **preference: Any) -> dict:
        return await self._request("POST", f"/agents/{role}/model", json=preference)

    # -- memory ----------------------------------------------------------- #
    async def list_memory(self, project_id: str, category: str | None = None) -> list[dict]:
        params = {"project_id": project_id}
        if category:
            params["category"] = category
        return await self._request("GET", "/memory", params=params)

    async def remember(self, project_id: str, category: str, key: str, value: str, **extra: Any) -> dict:
        return await self._request(
            "POST", "/memory",
            json={"project_id": project_id, "category": category, "key": key, "value": value, **extra},
        )

    async def forget(self, project_id: str, key: str, category: str | None = None) -> dict:
        params = {"project_id": project_id, "key": key}
        if category:
            params["category"] = category
        return await self._request("DELETE", "/memory", params=params)

    # -- usage ------------------------------------------------------------ #
    async def usage(self, by: str = "provider") -> dict:
        return await self._request("GET", "/usage", params={"by": by})

    # -- events (SSE) ----------------------------------------------------- #
    async def events(self, session_id: str | None = None) -> AsyncIterator[dict]:
        """Yield parsed SSE events from ``/events`` until the stream closes."""
        params = {"session_id": session_id} if session_id else None
        async with self.client.stream(
            "GET", f"{self.base_url}/events", headers=self._headers(), params=params, timeout=None
        ) as response:
            if response.status_code >= 400:
                await response.aread()
                self._raise(response)
            event_name = "message"
            async for line in response.aiter_lines():
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data = line[len("data:"):].strip()
                    try:
                        payload = json.loads(data)
                    except json.JSONDecodeError:
                        payload = {"raw": data}
                    yield {"type": event_name, "data": payload}
                elif line == "":
                    event_name = "message"
