# API Providers

NEXUS CODE is **BYOK** (bring your own key). You register providers with your own
accounts; NEXUS never requires buying NEXUS credits and never stores your keys in
SQLite, JSON config or logs.

This document describes the providers that are **actually implemented** in
`nexus/providers/` and how to connect them.

## Supported providers

| `--type` | Adapter | Default base URL | Default capabilities* |
|----------|---------|------------------|-----------------------|
| `openai` | `OpenAIAdapter` | `https://api.openai.com/v1` | text, streaming, tool calling, structured JSON |
| `anthropic` | `AnthropicAdapter` | `https://api.anthropic.com` | text, streaming, tool calling, image input |
| `google` | `GoogleAdapter` | `https://generativelanguage.googleapis.com/v1beta` | text, streaming, tool calling, structured JSON, image input |
| `ollama` | `OllamaAdapter` | `http://localhost:11434` | text, streaming |
| `llama_cpp` | `LlamaCppAdapter` | `http://localhost:8080/v1` | text, streaming |
| `custom_openai` | `CustomOpenAIAdapter` | *must be supplied* | text, streaming, tool calling, structured JSON |

\* Capabilities declared for the provider's transport. Per-model capabilities can
be refined in the registry; unknown capabilities are simply **not** declared.

## Obtaining an API key

- **OpenAI** — create a key at <https://platform.openai.com> → *API keys*.
- **Anthropic** — create a key in the Anthropic Console (<https://console.anthropic.com>).
- **Google Gemini** — create an API key in Google AI Studio (<https://ai.google.dev>).
- **Ollama** — runs locally; no key is needed for the local server. A key may be
  required for proxied/cloud deployments.
- **llama.cpp** — runs locally via `llama-server`; no key is needed.
- **Custom** — depends on the endpoint; a key is optional.

## Connecting a provider (CLI)

```bash
# Cloud provider (the key is prompted for and hidden; nothing is echoed)
nexus providers add openai --type openai --name "OpenAI"
nexus providers test openai          # sends a real minimal request
nexus models refresh openai          # discover and store the model list

# Local server
nexus providers add local --type ollama --local --base-url http://localhost:11434
nexus providers test local
nexus models refresh local

# Custom OpenAI-compatible endpoint
nexus providers add my-endpoint --type custom_openai \
    --base-url https://llm.example.com/v1 --name "Internal LLM"
```

Keys can also be supplied non-interactively for CI via a `--api-key` argument or
the environment convention `NEXUS_SECRET__<REF>` (see `API_SECURITY.md`); values
are never written to logs.

## Managing providers

```bash
nexus providers list                 # table of configured providers
nexus providers enable  <id>
nexus providers disable <id>         # kept in config but excluded from routing
nexus providers remove  <id> --yes   # also deletes models + stored credential
nexus models list [--provider <id>]  # registered models and their capabilities
nexus models refresh  <id>           # re-discover from the live provider
nexus models set-default <id> <model>
nexus models set <provider>/<model> --context-window 200000 \
    --input-price 0.0005 --output-price 0.0015
```

## Connecting a provider (REST API)

See `NEXUS_PUBLIC_API.md`. The relevant calls are `POST /providers`,
`POST /providers/{id}/test`, `POST /providers/{id}/models/refresh`, `GET /models`
and `PATCH /providers/{id}`. API responses contain provider configuration and
**never** the raw key (only a masked reference).

## Connecting a provider (Python SDK)

```python
from nexus.sdk.python import NexusClient

async with NexusClient("http://127.0.0.1:8765", token="…") as c:
    await c.add_provider(id="openai", provider_type="openai", api_key="sk-…")
    print(await c.test_provider("openai"))
    print(await c.refresh_models("openai"))
    print(await c.list_models())
```

## Connection status values

`test_connection` returns one of the statuses defined in `ConnectionStatus`:
`connected`, `auth_failed`, `invalid_endpoint`, `model_not_found`,
`rate_limited`, `network_error`, `timeout`, `untested`, `unknown_error`. A
provider is **never** reported connected just because a key was entered — a real
request must succeed.

## Where configuration is stored

- Non-secret provider configuration → SQLite (`model_providers` table).
- API keys → OS credential manager via `keyring` (Windows Credential Manager /
  macOS Keychain / Secret Service), referenced by an opaque `api_key_ref`.
- If no OS backend is available, NEXUS falls back to an encrypted local file and
  `nexus doctor` reports the backend as **not secure-equivalent**.

## Adding a provider type that is not listed

See `PROVIDER_DEVELOPMENT.md`.
