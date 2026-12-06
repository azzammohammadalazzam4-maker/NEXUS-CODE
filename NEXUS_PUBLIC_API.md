# NEXUS Public Developer API

This is the API **NEXUS provides to your own applications** — separate from the
external model-provider APIs (see `API_PROVIDERS.md`). Start it with:

```bash
nexus serve --host 127.0.0.1 --port 8765       # http://127.0.0.1:8765
# interactive docs: http://127.0.0.1:8765/docs
```

## Authentication and authorization

- If an API token is configured (`NEXUS_API_TOKEN` or `api_token` in config), all
  routes except `/health` and `/version` require
  `Authorization: Bearer <token>` and the token is compared in constant time.
- If no token is set, protected routes accept **loopback clients only**
  (`127.0.0.1`, `::1`, `localhost`); remote requests get `403`.

The NEXUS token is independent of provider keys. Provider keys are **never**
returned by this API.

## Error format

Engine errors (`NexusError`) return:

```json
{ "error": "message", "code": "machine_code", "details": {} }
```

Validation/permission errors raised as `HTTPException` are wrapped by FastAPI:

```json
{ "detail": { "error": "message", "code": "machine_code", "details": {} } }
```

The Python and TypeScript SDKs normalise both shapes.

## Endpoints

### Meta (public)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | DB health, provider/model counts |
| GET | `/version` | `{name, version}` |

### Projects

| Method | Path | Description |
|--------|------|-------------|
| POST | `/projects` | Create a project (`name` required; optional `id`, `root_path`, `metadata`) → `201`; `409` if the id exists |
| GET | `/projects` | List projects |
| GET | `/projects/{id}` | Get one project (`404` if missing) |
| DELETE | `/projects/{id}` | Delete a project (`404` if missing) |

### Sessions

| Method | Path | Description |
|--------|------|-------------|
| POST | `/sessions` | Create a session (`404` if `project_id` does not exist) → `201` |
| GET | `/sessions` | List sessions; optional `?project_id=` filter |
| GET | `/sessions/{id}` | Get one session (`404` if missing) |

### Providers

| Method | Path | Description |
|--------|------|-------------|
| GET | `/providers` | List configured providers (no secrets) |
| POST | `/providers` | Register a provider → `201`; `422` on unknown `provider_type` |
| PATCH | `/providers/{id}` | Enable/disable (`{"enabled": bool}`) |
| DELETE | `/providers/{id}` | Delete provider, models and stored credential |
| POST | `/providers/{id}/test` | Real connection test; optional `?model=` |
| POST | `/providers/{id}/models/refresh` | Discover and store models |

### Models

| Method | Path | Description |
|--------|------|-------------|
| GET | `/models` | List models; optional `?provider_id=` |
| POST | `/models/{provider_id}/{model_id}/prefer` | Mark preferred (`?preferred=true|false`) |

### Routing and generation

| Method | Path | Description |
|--------|------|-------------|
| POST | `/routing/decision` | Explain which model would be chosen and why |
| POST | `/generate` | One generation through the adaptive router |

### Tasks (agent team)

| Method | Path | Description |
|--------|------|-------------|
| POST | `/tasks` | Run a goal. Body: `goal`, optional `project_root`, `routing_mode`, `preferred_model`, `execution_mode`, `concurrency`, `verify_command`, `project_id`, `run_id`. Returns the execution report plus `run_id`. |
| GET | `/tasks` | List persisted tasks; optional `?project_id=` and `?status=` |
| GET | `/tasks/{task_id}` | Task status and stored result (`404` if missing) |
| POST | `/tasks/{run_id}/cancel` | Cancel an in-flight run by its `run_id` |

`POST /tasks` is synchronous: it returns when the run finishes. To cancel, supply
your own `run_id`, issue the request from a background task, then call
`POST /tasks/{run_id}/cancel`. A cancelled run returns `409` with
`code = "cancelled"`.

### Agents

| Method | Path | Description |
|--------|------|-------------|
| GET | `/agents` | The nine agents with their model policy/model |
| POST | `/agents/{role}/model` | Set `{policy, model, routing_mode}` for an agent |

### Memory

| Method | Path | Description |
|--------|------|-------------|
| GET | `/memory` | List entries; `project_id` required, optional `category` |
| POST | `/memory` | Store an entry (`category` from the memory engine's known set) → `201` |
| DELETE | `/memory` | Delete by `project_id` + `key` (+ optional `category`) |

### Usage

| Method | Path | Description |
|--------|------|-------------|
| GET | `/usage` | Aggregate usage; `?by=provider\|model\|agent\|project\|time` |

### Events (Server-Sent Events)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/events` | SSE stream of execution events (payloads are redacted); optional `?session_id=` |

Event names include `task.started`, `plan.created`, `agent.started`,
`agent.completed`, `agent.failed`, `router.decision`, `provider.fallback`,
`tool.executed`, `task.completed`.

## End-to-end example

```bash
TOKEN=…            # your NEXUS_API_TOKEN
BASE=http://127.0.0.1:8765

curl -s -H "Authorization: Bearer $TOKEN" -X POST "$BASE/projects" \
     -H 'content-type: application/json' \
     -d '{"name":"Demo","root_path":"/path/to/repo"}'

curl -s -H "Authorization: Bearer $TOKEN" -X POST "$BASE/tasks" \
     -H 'content-type: application/json' \
     -d '{"goal":"Add a health check endpoint","run_id":"run-1","verify_command":"pytest -q"}'

curl -s -H "Authorization: Bearer $TOKEN" "$BASE/tasks?status=succeeded"
```

## Python SDK

```python
from nexus.sdk.python import NexusClient, NexusAPIError

async with NexusClient("http://127.0.0.1:8765", token="…") as c:
    project = await c.create_project("Demo", root_path="/path/to/repo")
    report = await c.run_task("Add a health check endpoint", run_id="run-1",
                              verify_command="pytest -q")
    print(report["summary"])
```

## TypeScript SDK

See `sdk/typescript/` (`NexusClient`) — same endpoints, `fetch`-based, dependency-free.
