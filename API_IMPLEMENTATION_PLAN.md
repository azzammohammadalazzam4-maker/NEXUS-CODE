# NEXUS CODE — API Implementation Plan

This document is the plan required by Section 2 of the API integration mission.
It describes the API architecture that already exists in the repository, what is
implemented, what is missing, what was modified, the integration points, the
security requirements and the testing strategy. It reflects the **actual** code
in `nexus/` — nothing here is aspirational unless explicitly marked
*planned / not implemented*.

## 1. Two distinct API systems

NEXUS deliberately keeps two API concepts apart (Section 13 of the mission):

| System | Direction | Implemented in |
|--------|-----------|----------------|
| **External model-provider APIs** | NEXUS → OpenAI / Anthropic / Gemini / Ollama / llama.cpp / custom | `nexus/providers/*` (adapters) |
| **NEXUS public developer API** | third-party apps → NEXUS | `nexus/apps/api/main.py` (FastAPI server) |

The two never share a key path: provider credentials live in the OS credential
store and are used only by adapters; the NEXUS public API is authorised with a
separate bearer token and never returns provider secrets.

## 2. Existing architecture (as found)

```
nexus/
  shared/        schemas.py  — GenerationRequest/Result, ModelInfo, ProviderConfig,
                               TaskProfile, RoutingDecision, ConnectionTestResult …
                 types.py    — Capability, ProviderType, RoutingMode, ExecutionMode,
                               ConnectionStatus, TaskStatus … (enums; source of truth)
                 errors.py   — NexusError hierarchy with retryable/http_status/code
  providers/     base.py     — ProviderAdapter ABC + shared HTTP error translation
                 openai.py / anthropic.py / google.py / ollama.py / llama_cpp.py / custom.py
                 factory.py  — build_adapter(config) resolves the secret securely
                 store.py    — SQLite config + OS-credential secrets + adapter cache
                 registry.py — ModelRegistry (real discovery + user overrides)
                 manager.py  — ProviderManager used by CLI/API
  intelligence/  router.py   — AdaptiveModelRouter (selection + fallback + usage)
                 adaptive.py — performance history scoring
                 usage.py    — UsageTracker (records/aggregates/CSV export)
                 resources.py— ResourceMonitor (concurrency recommendation)
  agents/        base.py, specialized.py (9 agents), registry.py (per-agent prefs),
                 planner.py, scheduler.py, orchestrator.py
  security/      secrets.py  — keyring + Fernet file fallback
                 redaction.py— masking + log redaction
                 policy.py   — validate_endpoint (SSRF), local-only, source sharing
  apps/cli/      main.py     — `nexus` Typer CLI
  apps/api/      main.py, schemas.py — FastAPI server + SSE
  sdk/python/    client.py   — async Python client
```

The engine holds **one** provider contract (`ProviderAdapter`) and **one** router.
Agents never speak HTTP directly; they call the router, which calls the adapter.

## 3. What is already implemented

- Unified provider contract with capability declarations, streaming, tool calls,
  structured JSON, image input, token usage, context limits, cancellation (via
  async task cancellation) and error translation.
- Real adapters: OpenAI, Anthropic, Google Gemini, Ollama, llama.cpp, custom
  OpenAI-compatible.
- Secure credential storage (OS credential manager, with an explicitly-labelled
  encrypted-file fallback) and secret masking/redaction.
- Provider CRUD, enable/disable, default model, connection testing with real
  minimal requests, model discovery/refresh, fallback providers.
- Unified model registry that never invents capabilities or pricing.
- Adaptive router with seven routing modes, capability filtering, scoring,
  explanations, bounded retries + exponential backoff and controlled fallback.
- Usage tracking (tokens, latency, estimated cost, errors, retries) and CSV export.
- Nine agents, each able to use a different model via user preferences.
- CLI surface, FastAPI server with auth + SSE, async Python SDK.
- Test suite (unit + integration + API + CLI) run with `pytest`.

## 4. What was missing and is now added / modified

| Area | Change |
|------|--------|
| NEXUS public API | Added **projects** and **sessions** endpoints (create/list/get/delete). |
| NEXUS public API | Added **task status** endpoints: `GET /tasks`, `GET /tasks/{id}` with results. |
| NEXUS public API | Added real **task cancellation**: `POST /tasks/{run_id}/cancel` backed by an in-flight run registry (`_RUNS`) in `apps/api/main.py`. |
| Python SDK | Added `projects` / `sessions` / task status + cancel methods. |
| Tests | Added 9 API tests including a real (async) cancellation test. |
| TypeScript SDK | Added under `sdk/typescript/` (see *TypeScript SDK* below). |
| Docs | This document set (Section 19 + 22 of the mission). |

## 5. What still needs modification / is not implemented

- **Desktop application (Section 14)** — there is **no** Tauri/React desktop app
  in this repository. Provider management is exposed through the CLI and the REST
  API only. This is called out honestly in `API_IMPLEMENTATION_REPORT.md`.
- **Streaming through the public API** — `/generate` is non-streaming at the HTTP
  boundary; adapters implement streaming internally and the event bus exposes a
  Server-Sent Events stream for execution events.
- **Authoritative billing** — cost is always an *estimate* derived from declared
  model pricing. No provider billing integration exists.

## 6. Integration points

- **Agents → router → adapter**: single path; no per-agent HTTP clients.
- **Router → usage/adaptive**: every generation is recorded for scoring and usage.
- **Store → factory → adapters**: adapter construction is the only place a
  credential is read.
- **API/CLI/SDK → engine**: all three call the same runtime (`nexus.core.runtime`).

## 7. Security requirements (mandatory, Section 17)

Implemented controls: OS credential storage; secret masking; HTTPS required for
non-local endpoints; endpoint validation; SSRF protection for custom endpoints
(`validate_endpoint` rejects private/link-local/reserved targets unless the
provider is explicitly local); request timeouts; log redaction; bearer-token
access control (constant-time comparison) with loopback-only fallback; local-only
enforcement; secure deletion of credentials on provider removal.

## 8. Testing strategy

- Deterministic, offline tests using `FakeAdapter` and `respx`-mocked HTTP; the
  standard suite never needs paid API access and never hits the network.
- Isolated `NEXUS_HOME` per test; in-memory secret store.
- Coverage areas: provider registration/deletion, secret retrieval, masking,
  connection testing, invalid credentials, model discovery/capabilities,
  streaming, tool calling, router decisions, fallback, rate limiting, timeouts,
  usage tracking, local-only enforcement, custom-endpoint validation, agent
  integration, API authentication and redaction.
- Real-provider tests are optional and require user-supplied credentials; they
  are not part of the default run.

## 9. Implementation order actually followed

The mission's PHASE 1–12 order is reflected in `PROJECT_PLAN.md` stages 1–9. The
API-integration work maps onto stages 2 (providers), 5 (intelligence), 6
(security) and 7 (API/SDK); stages 8–9 remain partial/in-progress.
