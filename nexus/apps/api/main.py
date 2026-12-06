"""FastAPI application exposing NEXUS CODE over HTTP.

Authentication
--------------
When ``NEXUS_API_TOKEN`` (or ``api_token`` in the config file) is set, every
protected route requires ``Authorization: Bearer <token>`` and the token is
compared in constant time. When it is *not* set, the API only accepts loopback
clients so an un-configured instance can never be driven from the network.

Streaming
---------
``GET /events`` relays the engine's event bus over Server-Sent Events. Event
payloads are already redacted by the bus before they reach a subscriber.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from nexus import __version__
from nexus.apps.api.schemas import (
    AgentPreferenceRequest,
    GenerateRequest,
    GenerateResponse,
    MemoryRequest,
    ProjectCreateRequest,
    ProviderCreateRequest,
    ProviderPatchRequest,
    RoutingDecisionRequest,
    SessionCreateRequest,
    TaskRunRequest,
)
from nexus.core.config import get_settings
from nexus.core.runtime import get_runtime
from nexus.shared.errors import NexusError
from nexus.shared.schemas import ChatMessage, GenerationRequest, TaskProfile, ToolSpec
from nexus.shared.types import Capability

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}

# In-flight agent runs, keyed by run id, so a long goal can be cancelled.
_RUNS: dict[str, asyncio.Task] = {}


# --------------------------------------------------------------------------- #
# Authentication
# --------------------------------------------------------------------------- #
def require_auth(request: Request) -> None:
    """Enforce the configured bearer token, or restrict to loopback."""
    token = get_settings().api_token
    if token:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail=_err("Missing bearer token.", "unauthorized"))
        supplied = header[7:].strip()
        if not secrets.compare_digest(supplied, token):
            raise HTTPException(status_code=401, detail=_err("Invalid API token.", "unauthorized"))
        return
    client = request.client
    host = client.host if client else None
    if host not in _LOOPBACK:
        raise HTTPException(
            status_code=403,
            detail=_err("No API token configured; remote access is refused.", "forbidden"),
        )


def _err(message: str, code: str) -> dict:
    return {"error": message, "code": code, "details": {}}


# --------------------------------------------------------------------------- #
# Application factory
# --------------------------------------------------------------------------- #
@asynccontextmanager
async def _lifespan(app: FastAPI):
    yield
    await get_runtime().aclose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="NEXUS CODE API",
        version=__version__,
        description="Autonomous AI software engineering platform — multi-provider by design.",
        lifespan=_lifespan,
    )

    @app.exception_handler(NexusError)
    async def _nexus_error_handler(_: Request, exc: NexusError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": exc.message, "code": exc.code, "details": exc.details},
        )

    # -- public routes ---------------------------------------------------- #
    @app.get("/health", tags=["meta"])
    async def health() -> dict:
        rt = get_runtime()
        ok, detail = rt.db.healthy()
        return {
            "status": "ok" if ok else "degraded",
            "version": __version__,
            "database": detail,
            "providers": len(rt.provider_store.list()),
            "models": len(rt.registry.list()),
        }

    @app.get("/version", tags=["meta"])
    async def version() -> dict:
        return {"name": "nexus-code", "version": __version__}

    router = APIRouter(dependencies=[Depends(require_auth)])

    # -- projects --------------------------------------------------------- #
    @router.post("/projects", tags=["projects"], status_code=201)
    async def create_project(body: ProjectCreateRequest) -> dict:
        db = get_runtime().db
        project_id = body.id or str(uuid.uuid4())
        if db.query_one("SELECT id FROM projects WHERE id = ?", (project_id,)):
            raise HTTPException(409, _err(f"Project '{project_id}' already exists.", "conflict"))
        now = _now()
        db.execute(
            "INSERT INTO projects (id, name, root_path, created_at, updated_at, metadata_json)"
            " VALUES (?,?,?,?,?,?)",
            (project_id, body.name, body.root_path, now, now, json.dumps(body.metadata)),
        )
        return {"id": project_id, "name": body.name, "root_path": body.root_path,
                "created_at": now, "updated_at": now, "metadata": body.metadata}

    @router.get("/projects", tags=["projects"])
    async def list_projects() -> list[dict]:
        rows = get_runtime().db.query("SELECT * FROM projects ORDER BY created_at")
        return [_project_out(r) for r in rows]

    @router.get("/projects/{project_id}", tags=["projects"])
    async def get_project(project_id: str) -> dict:
        row = get_runtime().db.query_one("SELECT * FROM projects WHERE id = ?", (project_id,))
        if not row:
            raise HTTPException(404, _err(f"Project '{project_id}' not found.", "not_found"))
        return _project_out(row)

    @router.delete("/projects/{project_id}", tags=["projects"])
    async def delete_project(project_id: str) -> dict:
        cursor = get_runtime().db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if cursor.rowcount == 0:
            raise HTTPException(404, _err(f"Project '{project_id}' not found.", "not_found"))
        return {"deleted": True, "project_id": project_id}

    # -- sessions --------------------------------------------------------- #
    @router.post("/sessions", tags=["sessions"], status_code=201)
    async def create_session(body: SessionCreateRequest) -> dict:
        db = get_runtime().db
        if body.project_id and not db.query_one("SELECT id FROM projects WHERE id = ?", (body.project_id,)):
            raise HTTPException(404, _err(f"Project '{body.project_id}' not found.", "not_found"))
        session_id = str(uuid.uuid4())
        now = _now()
        db.execute(
            "INSERT INTO sessions (id, project_id, title, status, created_at, updated_at, metadata_json)"
            " VALUES (?,?,?,?,?,?,?)",
            (session_id, body.project_id, body.title, "active", now, now, json.dumps(body.metadata)),
        )
        return {"id": session_id, "project_id": body.project_id, "title": body.title,
                "status": "active", "created_at": now, "updated_at": now, "metadata": body.metadata}

    @router.get("/sessions", tags=["sessions"])
    async def list_sessions(project_id: str | None = None) -> list[dict]:
        db = get_runtime().db
        if project_id:
            rows = db.query("SELECT * FROM sessions WHERE project_id = ? ORDER BY created_at", (project_id,))
        else:
            rows = db.query("SELECT * FROM sessions ORDER BY created_at")
        return [_session_out(r) for r in rows]

    @router.get("/sessions/{session_id}", tags=["sessions"])
    async def get_session(session_id: str) -> dict:
        row = get_runtime().db.query_one("SELECT * FROM sessions WHERE id = ?", (session_id,))
        if not row:
            raise HTTPException(404, _err(f"Session '{session_id}' not found.", "not_found"))
        return _session_out(row)

    # -- providers -------------------------------------------------------- #
    @router.get("/providers", tags=["providers"])
    async def list_providers() -> list[dict]:
        return [p.model_dump(mode="json") for p in get_runtime().provider_store.list()]

    @router.post("/providers", tags=["providers"], status_code=201)
    async def add_provider(body: ProviderCreateRequest) -> dict:
        rt = get_runtime()
        from nexus.providers.manager import ProviderManager
        from nexus.shared.types import ProviderType

        try:
            ProviderType(body.provider_type)
        except ValueError:
            raise HTTPException(422, _err(f"Unknown provider type '{body.provider_type}'.", "validation_error"))
        cfg = ProviderManager(rt.provider_store, rt.registry).add_provider(
            provider_id=body.id,
            name=body.name or body.id,
            provider_type=body.provider_type,
            base_url=body.base_url,
            api_key=body.api_key,
            default_model=body.default_model,
            is_local=body.is_local,
            timeout=body.timeout,
            custom_headers=body.custom_headers,
            declared_capabilities=body.declared_capabilities,
            fallback_provider_ids=body.fallback_provider_ids,
        )
        return cfg.model_dump(mode="json")

    @router.patch("/providers/{provider_id}", tags=["providers"])
    async def patch_provider(provider_id: str, body: ProviderPatchRequest) -> dict:
        rt = get_runtime()
        if body.enabled is None:
            return rt.provider_store.require(provider_id).model_dump(mode="json")
        cfg = rt.provider_store.set_enabled(provider_id, body.enabled)
        return cfg.model_dump(mode="json")

    @router.delete("/providers/{provider_id}", tags=["providers"])
    async def delete_provider(provider_id: str) -> dict:
        rt = get_runtime()
        rt.db.execute("DELETE FROM model_configurations WHERE provider_id = ?", (provider_id,))
        if not rt.provider_store.delete(provider_id):
            raise HTTPException(404, _err(f"Provider '{provider_id}' not found.", "not_found"))
        return {"deleted": True, "provider_id": provider_id}

    @router.post("/providers/{provider_id}/test", tags=["providers"])
    async def test_provider(provider_id: str, model: str | None = None) -> dict:
        rt = get_runtime()
        from nexus.providers.manager import ProviderManager

        result = await ProviderManager(rt.provider_store, rt.registry).test_connection(provider_id, model)
        return result.model_dump(mode="json")

    @router.post("/providers/{provider_id}/models/refresh", tags=["models"])
    async def refresh_models(provider_id: str) -> dict:
        rt = get_runtime()
        from nexus.providers.manager import ProviderManager

        models = await ProviderManager(rt.provider_store, rt.registry).refresh_models(provider_id)
        return {"provider_id": provider_id, "count": len(models), "models": [m.model_dump(mode="json") for m in models]}

    # -- models ----------------------------------------------------------- #
    @router.get("/models", tags=["models"])
    async def list_models(provider_id: str | None = None) -> list[dict]:
        return [m.model_dump(mode="json") for m in get_runtime().registry.list(provider_id)]

    @router.post("/models/{provider_id}/{model_id}/prefer", tags=["models"])
    async def prefer_model(provider_id: str, model_id: str, preferred: bool = True) -> dict:
        get_runtime().registry.set_preferred(provider_id, model_id, preferred)
        return {"provider_id": provider_id, "model_id": model_id, "user_preferred": preferred}

    # -- routing ---------------------------------------------------------- #
    @router.post("/routing/decision", tags=["routing"])
    async def routing_decision(body: RoutingDecisionRequest) -> dict:
        rt = get_runtime()
        profile = TaskProfile(
            category=body.category,
            required_capabilities={Capability(c) for c in body.required_capabilities},
            estimated_context_tokens=body.estimated_context_tokens,
        )
        decision = rt.router.select(profile, mode=body.routing_mode, preferred=body.preferred_model)
        return decision.model_dump(mode="json")

    # -- generation ------------------------------------------------------- #
    @router.post("/generate", tags=["generation"], response_model=GenerateResponse)
    async def generate(body: GenerateRequest) -> GenerateResponse:
        rt = get_runtime()
        messages = [ChatMessage(role=m.role, content=m.content, name=m.name, tool_call_id=m.tool_call_id) for m in body.messages]
        tools = [ToolSpec(**t.model_dump()) for t in body.tools]

        def build_request(model) -> GenerationRequest:
            return GenerationRequest(
                model=model.model_id,
                messages=messages,
                system=body.system,
                tools=tools,
                temperature=body.temperature,
                max_tokens=body.max_tokens,
                response_format=body.response_format,
            )

        caps = {Capability(c) for c in body.required_capabilities}
        caps |= GenerationRequest(
            model="", messages=messages, tools=tools, response_format=body.response_format
        ).required_capabilities()
        profile = TaskProfile(
            category=body.category,
            required_capabilities=caps,
            estimated_context_tokens=sum(len(m.content) for m in messages) // 4 or None,
        )
        decision = rt.router.select(profile, mode=body.routing_mode, preferred=body.preferred_model)
        result = await rt.router.generate(
            profile,
            build_request,
            mode=body.routing_mode,
            preferred=body.preferred_model,
            project_id=body.project_id,
        )
        return GenerateResponse(
            text=result.text,
            tool_calls=[c.model_dump() for c in result.tool_calls],
            usage=result.usage.model_dump(),
            model=result.model,
            provider_id=result.provider_id,
            reason=decision.reason,
            latency_ms=result.latency_ms,
        )

    # -- tasks (agent team) ----------------------------------------------- #
    @router.post("/tasks", tags=["tasks"])
    async def run_task(body: TaskRunRequest) -> dict:
        rt = get_runtime()
        run_id = body.run_id or str(uuid.uuid4())
        if run_id in _RUNS:
            raise HTTPException(409, _err(f"Run '{run_id}' is already in progress.", "conflict"))

        async def _execute() -> dict:
            report = await rt.orchestrator.run_goal(
                body.goal,
                project_root=body.project_root,
                routing_mode=body.routing_mode,
                preferred_model=body.preferred_model,
                execution_mode=body.execution_mode,
                concurrency=body.concurrency,
                verify_command=body.verify_command,
                project_id=body.project_id,
            )
            return report.to_dict()

        inflight = asyncio.create_task(_execute())
        _RUNS[run_id] = inflight
        try:
            result = await inflight
        except asyncio.CancelledError:
            if inflight.cancelled():
                raise HTTPException(409, _err(f"Run '{run_id}' was cancelled.", "cancelled"))
            raise
        finally:
            _RUNS.pop(run_id, None)
        return {"run_id": run_id, **result}

    @router.get("/tasks", tags=["tasks"])
    async def list_tasks(project_id: str | None = None, status: str | None = None) -> list[dict]:
        db = get_runtime().db
        clauses: list[str] = []
        params: list[str] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = db.query(f"SELECT * FROM tasks{where} ORDER BY created_at", params)
        return [_task_out(r) for r in rows]

    @router.get("/tasks/{task_id}", tags=["tasks"])
    async def get_task(task_id: str) -> dict:
        row = get_runtime().db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if not row:
            raise HTTPException(404, _err(f"Task '{task_id}' not found.", "not_found"))
        return _task_out(row)

    @router.post("/tasks/{run_id}/cancel", tags=["tasks"])
    async def cancel_task(run_id: str) -> dict:
        inflight = _RUNS.get(run_id)
        if inflight is None:
            raise HTTPException(404, _err(f"No in-flight task '{run_id}'.", "not_found"))
        inflight.cancel()
        return {"cancelled": True, "run_id": run_id}

    # -- agents ----------------------------------------------------------- #
    @router.get("/agents", tags=["agents"])
    async def list_agents() -> list[dict]:
        from nexus.agents.specialized import AGENT_SPECS

        rt = get_runtime()
        prefs = _agent_prefs(rt)
        return [
            {
                "role": role.value,
                "name": spec.name,
                "description": spec.description,
                "category": spec.category.value,
                "tools": spec.tool_names,
                "policy": prefs.get(role.value, {}).get("policy", "automatic"),
                "model": prefs.get(role.value, {}).get("model"),
            }
            for role, spec in AGENT_SPECS.items()
        ]

    @router.post("/agents/{role}/model", tags=["agents"])
    async def set_agent_model(role: str, body: AgentPreferenceRequest) -> dict:
        from nexus.agents.registry import AgentRegistry
        from nexus.tools.registry import ToolRuntime

        rt = get_runtime()
        reg = AgentRegistry(rt.router, ToolRuntime(), db=rt.db)
        return reg.set_preference(role, policy=body.policy, model=body.model, routing_mode=body.routing_mode)

    # -- memory ----------------------------------------------------------- #
    @router.get("/memory", tags=["memory"])
    async def list_memory(project_id: str, category: str | None = None) -> list[dict]:
        from nexus.memory.engine import MemoryEngine

        return MemoryEngine(get_runtime().db).list(project_id, category=category)

    @router.post("/memory", tags=["memory"], status_code=201)
    async def remember(body: MemoryRequest) -> dict:
        from nexus.memory.engine import MemoryEngine

        return MemoryEngine(get_runtime().db).remember(
            body.project_id,
            category=body.category,
            key=body.key,
            value=body.value,
            importance=body.importance,
            metadata=body.metadata,
        )

    @router.delete("/memory", tags=["memory"])
    async def forget(project_id: str, key: str, category: str | None = None) -> dict:
        from nexus.memory.engine import MemoryEngine

        removed = MemoryEngine(get_runtime().db).forget(project_id, key=key, category=category)
        return {"removed": removed}

    # -- usage ------------------------------------------------------------ #
    @router.get("/usage", tags=["usage"])
    async def usage(by: str = "provider") -> dict:
        from nexus.intelligence.usage import UsageTracker

        tracker = UsageTracker(get_runtime().db)
        fn = {
            "provider": tracker.by_provider,
            "model": tracker.by_model,
            "agent": tracker.by_agent,
            "project": tracker.by_project,
            "time": tracker.over_time,
        }.get(by, tracker.by_provider)
        return {"by": by, "rows": fn()}

    # -- events (SSE) ----------------------------------------------------- #
    @router.get("/events", tags=["events"])
    async def events(request: Request, session_id: str | None = None) -> StreamingResponse:
        bus = get_runtime().events

        async def stream():
            yield ": nexus event stream\n\n"
            async for event in bus.stream(session_id):
                if await request.is_disconnected():
                    break
                payload = json.dumps(event.to_dict(), default=str)
                yield f"event: {event.type}\ndata: {payload}\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    app.include_router(router)
    return app


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project_out(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "root_path": row.get("root_path"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "metadata": json.loads(row.get("metadata_json") or "{}"),
    }


def _session_out(row: dict) -> dict:
    return {
        "id": row["id"],
        "project_id": row.get("project_id"),
        "title": row["title"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "metadata": json.loads(row.get("metadata_json") or "{}"),
    }


def _task_out(row: dict) -> dict:
    return {
        "id": row["id"],
        "project_id": row.get("project_id"),
        "session_id": row.get("session_id"),
        "parent_id": row.get("parent_id"),
        "title": row["title"],
        "description": row.get("description", ""),
        "category": row.get("category"),
        "status": row["status"],
        "agent_role": row.get("agent_role"),
        "depends_on": json.loads(row.get("depends_on_json") or "[]"),
        "result": json.loads(row.get("result_json") or "{}"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _agent_prefs(rt) -> dict:
    try:
        from nexus.agents.registry import AgentRegistry
        from nexus.tools.registry import ToolRuntime

        return AgentRegistry(rt.router, ToolRuntime(), db=rt.db).get_preferences()
    except Exception:  # noqa: BLE001 - preferences are advisory
        return {}


app = create_app()
