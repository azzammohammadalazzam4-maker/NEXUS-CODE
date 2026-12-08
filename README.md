# NEXUS CODE

**NEXUS CODE** is an open-source, autonomous AI software engineering platform. It
understands a project, plans engineering work, routes each task to an appropriate
AI model, executes real file changes and commands, runs tests, repairs failures,
verifies results, and reports honestly what actually happened.

It is **not** a chatbot and **not** a thin wrapper around a single AI provider.
It is a real engine with a multi-provider model layer, a capability-aware adaptive
router, a multi-agent system, safe execution controls, persistent project memory,
verification, a REST API and SDKs.

## Status

This repository is in **active early development**. See
[IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) for exactly what is
implemented, tested and incomplete. Nothing in the docs claims functionality that
is not implemented.

## Highlights

- **Multi-provider by design** — OpenAI, Anthropic, Google Gemini, Ollama,
  llama.cpp-compatible servers and any OpenAI-compatible endpoint (BYOK).
- **Capability-aware adaptive router** — selects models by task category,
  required capabilities, availability, latency, cost and user policy. Seven
  routing modes. Never assumes a capability the provider does not declare.
- **Real connection testing** — sends an actual minimal request and reports the
  true outcome (connected, auth failed, rate limited, timeout, …).
- **Secure credentials** — API keys live in the OS credential manager, never in
  SQLite, JSON or logs; credentials are masked in the UI/CLI/API.
- **Multi-agent system** — Architect, Planner, Developer, Researcher, Debugger,
  Tester, Reviewer, Documentation and Integration agents with per-agent model
  preferences.
- **Safe execution** — permission profiles (trusted / restricted / sandboxed),
  path-scoping, dangerous-command approval, SSRF-protected custom endpoints,
  local-only enforcement.
- **REST API + CLI + SDKs** — FastAPI server with auth and Server-Sent Events,
  a `nexus` CLI with 18 commands, and a TypeScript SDK (source only, not built).

## Requirements

- Python 3.11+ (developed on 3.12)
- Node.js 18+ only to rebuild the TypeScript SDK (it ships unbuilt)

## Install

```bash
# from the repository root
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS/Linux
pip install -e ".[dev]"
```

## Quick start

```bash
# 1. See available commands
nexus version

# 2. Add a provider (the API key is prompted for and stored securely)
nexus providers add openai --type openai --name openai --api-key "sk-..."
nexus providers test openai

# 3. Inspect discovered models
nexus models list

# 4. Run a task
nexus run "Add a health check endpoint to this FastAPI app"

# 5. Serve the API
nexus serve --port 8000
```

## Repository layout

```
nexus/
  shared/         # types, schemas, protocols, errors (leaf contract layer)
  core/           # runtime, config, db, events, logging, planner, execution
  providers/      # provider interface + adapters + registry + connection tests
  intelligence/   # adaptive router, resource monitor, usage tracking, benchmarks
  agents/         # base agent + 9 specialized agents + orchestrator
  memory/         # project-scoped persistent memory
  tools/          # filesystem, terminal, git, search, testing tools
  security/       # secrets, redaction, permissions, policy
  apps/cli/       # `nexus` command-line interface
  apps/api/       # FastAPI server with auth and SSE events
  sdk/python/     # Python SDK
sdk/typescript/   # TypeScript SDK (source only — not built in this repo)
tests/            # 9 test files, 124 tests
```

There is **no desktop application**. The project plan's desktop stage is
`not implemented`, and `PROJECT_PLAN.md` says so.

There is **no `docs/` directory**. Guides live at the repository root:
`ARCHITECTURE.md`, `SECURITY_DESIGN.md`, `PROJECT_PLAN.md`, `API_PROVIDERS.md`,
`API_SECURITY.md`, `API_TROUBLESHOOTING.md`, `NEXUS_PUBLIC_API.md`,
`LOCAL_MODELS.md`, `MODEL_ROUTING.md`, `PROVIDER_DEVELOPMENT.md`,
`API_IMPLEMENTATION_PLAN.md` and `API_IMPLEMENTATION_REPORT.md`.

`IMPLEMENTATION_STATUS.md` does not exist yet; `API_IMPLEMENTATION_REPORT.md`
plays that role.

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — system design
- [PROJECT_PLAN.md](PROJECT_PLAN.md) — staged plan and current stage (desktop = not implemented)
- [SECURITY_DESIGN.md](SECURITY_DESIGN.md) — threat model and controls
- [API_IMPLEMENTATION_REPORT.md](API_IMPLEMENTATION_REPORT.md) — point-by-point status of what works
- [API_TROUBLESHOOTING.md](API_TROUBLESHOOTING.md) — troubleshooting

## License

MIT — see [LICENSE](LICENSE).

Built and maintained by **محمد حسام العزام (Muhammad Husam Al-Azzam)** — PSHE Studio.
