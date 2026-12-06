"""REST API tests using the in-process Starlette TestClient.

Authentication is configured through ``NEXUS_API_TOKEN``; a second client
without a token exercises the loopback-only fallback.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from nexus.apps.api.main import create_app
from nexus.core.config import get_settings

_PLAN_JSON = '{"tasks":[{"id":"t1","title":"Implement","agent":"developer","category":"code_generation"}]}'


@pytest.fixture
def client(runtime, monkeypatch):
    monkeypatch.setenv("NEXUS_API_TOKEN", "test-token")
    get_settings(reload=True)
    with TestClient(create_app()) as c:
        c.headers.update({"Authorization": "Bearer test-token"})
        yield c


@pytest.fixture
def public_client(runtime):
    with TestClient(create_app()) as c:
        yield c


# --------------------------------------------------------------------------- #
# Meta + auth
# --------------------------------------------------------------------------- #
def test_health_and_version_are_public(public_client):
    health = public_client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    version = public_client.get("/version")
    assert version.json()["name"] == "nexus-code"


def test_protected_route_refuses_without_token(public_client):
    # The TestClient originates from a non-loopback host, so with no token set
    # (and no auth header) the request must be refused.
    assert public_client.get("/providers").status_code == 403


def test_invalid_token_is_rejected(client):
    resp = client.get("/providers", headers={"Authorization": "Bearer wrong"})
    assert resp.status_code == 401


def test_missing_token_is_rejected(client):
    resp = client.get("/providers", headers={"Authorization": ""})
    assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #
def test_provider_lifecycle_over_api(client):
    created = client.post(
        "/providers",
        json={
            "id": "p1",
            "provider_type": "custom_openai",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["id"] == "p1"

    listed = client.get("/providers").json()
    assert any(p["id"] == "p1" for p in listed)

    patched = client.patch("/providers/p1", json={"enabled": False})
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False

    deleted = client.delete("/providers/p1")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "provider_id": "p1"}
    assert client.delete("/providers/p1").status_code == 404


def test_add_provider_rejects_unknown_type(client):
    resp = client.post("/providers", json={"id": "x", "provider_type": "not-a-type"})
    assert resp.status_code == 422


# --------------------------------------------------------------------------- #
# Models + routing + generation
# --------------------------------------------------------------------------- #
def test_list_models_and_mark_preferred(client, register_provider):
    register_provider(models=None)
    models = client.get("/models").json()
    assert any(m["model_id"] == "fake-1" for m in models)

    pref = client.post("/models/fake/fake-1/prefer", params={"preferred": True})
    assert pref.status_code == 200
    assert pref.json()["user_preferred"] is True


def test_routing_decision_returns_a_compatible_model(client, register_provider):
    register_provider()
    resp = client.post("/routing/decision", json={"required_capabilities": ["text_generation"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["model"]["model_id"] == "fake-1"
    assert "reason" in body


def test_generate_uses_registered_provider(client, register_provider):
    register_provider(text="hello from the api")
    resp = client.post(
        "/generate",
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["text"] == "hello from the api"
    assert body["provider_id"] == "fake"
    assert body["model"] == "fake-1"


def test_generate_reports_no_compatible_model(client):
    # No providers registered at all -> routing must fail honestly.
    resp = client.post("/generate", json={"messages": [{"role": "user", "content": "hi"}]})
    assert resp.status_code >= 400


# --------------------------------------------------------------------------- #
# Tasks
# --------------------------------------------------------------------------- #
def test_run_task_returns_execution_report(client, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)
    resp = client.post(
        "/tasks",
        json={"goal": "build it", "project_root": str(tmp_path), "verify_command": "echo ok"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["status"] == "succeeded"
    assert "summary" in body


# --------------------------------------------------------------------------- #
# Agents
# --------------------------------------------------------------------------- #
def test_list_agents_returns_the_nine_roles(client):
    resp = client.get("/agents")
    assert resp.status_code == 200
    assert len(resp.json()) == 9


def test_set_agent_model_preference(client):
    resp = client.post("/agents/developer/model", json={"policy": "pinned", "model": "fake/fake-1"})
    assert resp.status_code == 200
    assert resp.json()["policy"] == "pinned"


# --------------------------------------------------------------------------- #
# Memory
# --------------------------------------------------------------------------- #
def test_memory_round_trip(client):
    created = client.post(
        "/memory",
        json={"project_id": "proj", "category": "convention", "key": "lang", "value": "python"},
    )
    assert created.status_code == 201

    listed = client.get("/memory", params={"project_id": "proj"}).json()
    assert any(r["key"] == "lang" for r in listed)

    removed = client.delete("/memory", params={"project_id": "proj", "key": "lang"})
    assert removed.status_code == 200
    assert removed.json()["removed"] == 1


def test_memory_list_requires_project_id(client):
    assert client.get("/memory").status_code == 422


# --------------------------------------------------------------------------- #
# Usage
# --------------------------------------------------------------------------- #
def test_usage_endpoint_returns_rows(client, register_provider):
    register_provider()
    client.post("/generate", json={"messages": [{"role": "user", "content": "hi"}]})
    resp = client.get("/usage", params={"by": "provider"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["by"] == "provider"
    assert isinstance(body["rows"], list)


# --------------------------------------------------------------------------- #
# Projects + sessions
# --------------------------------------------------------------------------- #
def test_project_lifecycle_over_api(client):
    created = client.post("/projects", json={"id": "p1", "name": "Demo", "root_path": "/tmp/demo"})
    assert created.status_code == 201, created.text
    assert created.json()["id"] == "p1"

    assert client.post("/projects", json={"id": "p1", "name": "Other"}).status_code == 409

    listed = client.get("/projects").json()
    assert any(p["id"] == "p1" for p in listed)

    got = client.get("/projects/p1")
    assert got.status_code == 200
    assert got.json()["name"] == "Demo"
    assert got.json()["root_path"] == "/tmp/demo"

    assert client.get("/projects/missing").status_code == 404

    deleted = client.delete("/projects/p1")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "project_id": "p1"}
    assert client.delete("/projects/p1").status_code == 404


def test_project_id_is_generated_when_omitted(client):
    resp = client.post("/projects", json={"name": "Auto"})
    assert resp.status_code == 201
    assert resp.json()["id"]


def test_session_lifecycle_over_api(client):
    client.post("/projects", json={"id": "p1", "name": "Demo"})
    created = client.post("/sessions", json={"project_id": "p1", "title": "First"})
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    assert created.json()["status"] == "active"

    listed = client.get("/sessions", params={"project_id": "p1"}).json()
    assert any(s["id"] == session_id for s in listed)

    got = client.get(f"/sessions/{session_id}")
    assert got.status_code == 200
    assert got.json()["title"] == "First"

    assert client.get("/sessions/missing").status_code == 404


def test_session_requires_existing_project(client):
    resp = client.post("/sessions", json={"project_id": "nope", "title": "x"})
    assert resp.status_code == 404


def test_session_without_project_is_allowed(client):
    resp = client.post("/sessions", json={"title": "standalone"})
    assert resp.status_code == 201
    assert resp.json()["project_id"] is None


# --------------------------------------------------------------------------- #
# Task management (status + cancel)
# --------------------------------------------------------------------------- #
def test_run_task_is_listable_and_inspectable(client, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)
    resp = client.post(
        "/tasks",
        json={"goal": "build it", "project_root": str(tmp_path), "run_id": "run-1"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["run_id"] == "run-1"

    tasks = client.get("/tasks").json()
    assert any(t["id"] == "t1" and t["status"] == "succeeded" for t in tasks)

    task = client.get("/tasks/t1")
    assert task.status_code == 200
    body = task.json()
    assert body["status"] == "succeeded"
    assert body["agent_role"] == "developer"
    assert isinstance(body["result"], dict)

    assert client.get("/tasks/missing").status_code == 404


def test_list_tasks_can_filter_by_status(client, register_provider, tmp_path: Path):
    register_provider(text=_PLAN_JSON)
    client.post("/tasks", json={"goal": "build it", "project_root": str(tmp_path)})

    assert client.get("/tasks", params={"status": "succeeded"}).json()
    assert client.get("/tasks", params={"status": "running"}).json() == []


def test_cancel_unknown_run_returns_404(client):
    assert client.post("/tasks/nope/cancel").status_code == 404


async def test_cancel_in_flight_run(runtime, register_provider, monkeypatch, tmp_path: Path):
    monkeypatch.setenv("NEXUS_API_TOKEN", "test-token")
    get_settings(reload=True)
    register_provider(text=_PLAN_JSON)

    async def slow_goal(*args, **kwargs):
        await asyncio.sleep(30)
        raise AssertionError("slow run should have been cancelled")

    runtime.orchestrator.run_goal = slow_goal

    transport = httpx.ASGITransport(app=create_app())
    headers = {"Authorization": "Bearer test-token"}
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers) as ac:
        run = asyncio.create_task(ac.post("/tasks", json={"goal": "slow", "run_id": "run-x"}))
        await asyncio.sleep(0.05)
        cancelled = await ac.post("/tasks/run-x/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json() == {"cancelled": True, "run_id": "run-x"}
        result = await run
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "cancelled"

