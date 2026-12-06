# NEXUS CODE — Architecture

> This document describes the architecture that is actually implemented in this
> repository (see `IMPLEMENTATION_STATUS.md` for the delta between design and
> current implementation).

## 1. Layers

```
                    ┌────────────────────────────────────────────┐
  Interfaces        │  Desktop (Tauri)   CLI (Typer)   REST API   │
                    │  Python SDK        TypeScript SDK           │
                    └───────────────┬────────────────────────────┘
                                    │  (all call the Runtime)
                    ┌───────────────▼────────────────────────────┐
  Core engine       │  Runtime  ·  Orchestrator  ·  Planner       │
                    │  Scheduler · Context · Verification · Events│
                    └───────────────┬────────────────────────────┘
                                    │
        ┌───────────────────────────┼─────────────────────────────┐
        ▼                           ▼                             ▼
  ┌───────────┐             ┌──────────────┐              ┌──────────────┐
  │ Providers │             │ Intelligence │              │   Agents     │
  │ adapters  │◄────────────│  Router /    │─────────────►│ 9 roles +    │
  │ registry  │             │ Adaptive /   │              │ orchestrator │
  └─────┬─────┘             │ Resources    │              └──────┬───────┘
        │                   └──────┬───────┘                     │
        ▼                          ▼                             ▼
  ┌────────────────────────────────────────────────────────────────────┐
  │  Security (secrets · redaction · permissions · policy)             │
  │  Storage (SQLite) · Memory · Tools · Events                        │
  └────────────────────────────────────────────────────────────────────┘
```

`nexus.shared` is the leaf contract layer: enums, Pydantic schemas, error
hierarchy. It imports nothing from the rest of the platform, which keeps the
contract stable and prevents circular dependencies.

## 2. Core engine

- **Runtime** (`nexus/core/runtime.py`) — owns the database, the event bus and the
  lazily-constructed subsystems. The CLI, API and SDK all obtain a `Runtime`.
- **Database** (`nexus/core/db.py`) — SQLite with a versioned migration runner,
  WAL mode, transactions and an integrity check. Designed so a PostgreSQL backend
  can replace it without changing the engine.
- **Events** (`nexus/core/events.py`) — async pub/sub bus. Every event is redacted
  before dispatch; events drive live progress over SSE and are recorded for
  history.
- **Planner / Execution / Verification** — the engineering loop phases
  (understand → plan → route → execute → test → repair → verify → deliver).

## 3. Provider layer

`nexus/providers/base.py` defines the single contract every provider implements:

```python
class ProviderAdapter(ABC):
    async def list_models(self) -> list[ModelInfo]: ...
    async def generate(self, req: GenerationRequest) -> GenerationResult: ...
    async def stream(self, req: GenerationRequest) -> AsyncIterator[StreamChunk]: ...
    async def test_connection(self, model_id: str | None) -> ConnectionTestResult: ...
```

Adapters (`openai.py`, `anthropic.py`, `google.py`, `ollama.py`, `llama_cpp.py`,
`custom.py`) translate this contract to each provider's real HTTP API. Provider
specific behaviour stays inside the adapter; the engine never sees provider HTTP
details.

- `ProviderStore` persists **non-secret** configuration in SQLite; secrets live in
  the OS credential store keyed by `api_key_ref`.
- `ModelRegistry` unifies model metadata across providers and stores it in
  `model_configurations` (`registry.py`).
- `ConnectionTester` performs real requests and maps outcomes to
  `ConnectionStatus`.

## 4. Intelligence layer

- **Adaptive Model Router** (`intelligence/router.py`) — filters the registry by
  required capabilities and policy, scores candidates, and returns a
  `RoutingDecision` with an explanation. Modes: automatic, best quality, fastest,
  lowest cost, local only, cloud only, manual.
- **Adaptive intelligence** (`intelligence/adaptive.py`) — records structured
  performance history (category, model, agent, duration, success) and derives
  confidence-weighted scores. It never trains model weights.
- **Resource monitor** (`intelligence/resources.py`) — best-effort CPU/RAM/GPU
  detection to bound agent concurrency and local model selection.
- **Usage tracking** (`intelligence/usage.py`) — records real token/cost data when
  the provider exposes it; labels estimates as estimates.

## 5. Agent system

`nexus/agents/base.py` defines an agent with role, tools, permissions, model
policy and context limits. Nine specialized agents build on it. The
`Orchestrator` runs the engineering loop: plan → schedule (dependency-aware) →
execute (bounded concurrency, file ownership) → verify → report. Agents never
call provider HTTP directly; they call the router + provider layer.

## 6. Storage model

SQLite tables (`nexus/core/db.py`): `projects`, `sessions`, `messages`, `tasks`,
`agents`, `agent_executions`, `model_providers`, `model_configurations`,
`tool_executions`, `verification_results`, `memory`, `benchmarks`,
`user_preferences`, `audit_logs`, `usage_records`, `routing_events`,
`connection_tests`, `performance_history`.

## 7. Interfaces

- **CLI** (`nexus/apps/cli`) — Typer + Rich.
- **API** (`nexus/apps/api`) — FastAPI, bearer-token auth, REST + SSE.
- **SDK** (`nexus/sdk/python`, `sdk/typescript`) — thin clients over the API.
- **Desktop** (`apps/desktop`) — Tauri 2 + React + TypeScript.

## 8. Design principles

1. Unknown information is `None`/"unknown" — never invented.
2. Working core over superficial feature coverage.
3. Provider-specific code isolated from the engine.
4. Secrets never touch SQLite, JSON, logs or Git.
5. Honesty: never report a task as verified unless a verification check passed.
