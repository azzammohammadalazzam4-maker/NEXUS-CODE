# Local Models

NEXUS supports local model servers as first-class providers. Local models keep
your source code on your machine and cost nothing per token.

This document covers the two local integrations that are actually implemented:
**Ollama** (`nexus/providers/ollama.py`) and **llama.cpp** server
(`nexus/providers/llama_cpp.py`).

## Ollama

The Ollama adapter talks to the documented API:

- model discovery — `GET /api/tags`
- chat — `POST /api/chat` (NDJSON streaming supported)

Default base URL: `http://localhost:11434`. An API key is optional and only used
for proxied/cloud deployments.

```bash
# 1. Start the server yourself (NEXUS never downloads models)
ollama serve
ollama pull llama3.1          # you decide which models to fetch

# 2. Register and verify
nexus providers add local --type ollama --local --base-url http://localhost:11434
nexus providers test local
nexus models refresh local
nexus models list --provider local
```

Tool calling is **not** declared by default for Ollama because support depends on
the specific local model. Declare it explicitly if your model supports it
(`--capability tool_calling`).

## llama.cpp (`llama-server`)

`llama-server` exposes an OpenAI-compatible `/v1/chat/completions` surface, so the
adapter reuses the OpenAI-compatible implementation with local defaults.

- Default base URL: `http://localhost:8080/v1`.
- Discovery and generation use the OpenAI-compatible endpoints.

```bash
llama-server -m model.gguf --port 8080
nexus providers add llama --type llama_cpp --local --base-url http://localhost:8080/v1
nexus providers test llama
nexus models refresh llama
```

## What "local" means for security

- `ollama` and `llama_cpp` providers are **forced** to `is_local = true` by the
  store, regardless of the flag passed in.
- Plain `http://` is permitted **only** for local hosts. Every non-local endpoint
  must use `https://`.
- Local endpoints are allowed to resolve to loopback. Non-local endpoints that
  resolve to private/internal addresses are rejected (SSRF guard).

## Local-only mode

Local-only mode guarantees that no request can leave the machine:

```bash
nexus config set local_only true
# or per run:
nexus run "…" --mode local_only
# or via environment:
NEXUS_LOCAL_ONLY=1 nexus run "…"
```

When enabled:

1. The router filters out every non-local model before scoring.
2. `enforce_local_only` raises `LocalOnlyViolation` if a cloud execution is
   somehow attempted.
3. If **no** local model is available, NEXUS raises an explicit error explaining
   that no local model is available — it never silently falls back to the cloud.

There is also a separate `allow_cloud_providers` switch that removes cloud models
from routing entirely without restricting execution to a single mode.

## Resource and concurrency behaviour

`nexus doctor` reports CPU, memory and GPU (when detectable), and the orchestrator
uses `ResourceMonitor.recommended_concurrency()` to bound parallelism. NEXUS does
**not** download large model files and does **not** manage GPU memory for you.

## Choosing a local model for a task

- `--mode local_only` or `--mode fastest` bias toward local models.
- `nexus models prefer local/llama3.1` marks a local model as user-preferred.
- Pin a specific model with `nexus run "…" --model local/llama3.1` (disables fallback).
