# NEXUS CODE — Project Plan

This plan follows the staged approach required by the master specification:
build a working foundation first, then layer capabilities, running tests at the
end of every stage.

## Stages

| Stage | Scope | Status |
|-------|-------|--------|
| 1. Foundation | Repo skeleton, shared contract, config, SQLite + migrations, logging, events, runtime | implemented |
| 2. Model infrastructure | Provider interface, adapters, provider store, model registry, connection tests, router | implemented |
| 3. Agent system | Base agent, 9 specialized agents, orchestrator, planner, scheduler | implemented |
| 4. Engineering capabilities | Project analyzer, file/terminal/git/search/test tools, context, verification | implemented |
| 5. Intelligence | Adaptive routing, resource monitoring, usage tracking, performance history | implemented |
| 6. Security | Secret storage, redaction, permissions, policy, SSRF/local-only guards | implemented |
| 7. API & SDK | FastAPI server, SSE events, Python SDK, TypeScript SDK | implemented |
| 8. Desktop | Tauri + React desktop application | not implemented |
| 9. Hardening | Test suite, docs, packaging | implemented |

Status notes: the full suite is 124 passing tests (offline). The TypeScript SDK
ships as source but was **not compiled** in this environment (the sandbox blocks
writing `node_modules`). There is **no desktop application**. See
`API_IMPLEMENTATION_REPORT.md` for the point-by-point status.

## Mission 2 — API integration

The second mission (multi-provider API infrastructure, `# NEXUS CO....txt`)
is addressed by stages 2, 5 and 6 primarily, plus the CLI/API/SDK surfaces. See
`API_IMPLEMENTATION_PLAN.md` and `API_IMPLEMENTATION_REPORT.md`.

## Guiding constraints

- Do not build a second project or replace the architecture.
- Real implementations, real connection tests, no fabricated results.
- BYOK only — the platform never requires buying NEXUS credits.
- Secrets are stored in the OS credential manager and masked everywhere else.
- Prioritize a working core over feature breadth.

## Non-goals (for this iteration)

- Training or fine-tuning model weights.
- Automatic download of large local model files.
- Claiming a container sandbox equals full isolation on the host.
