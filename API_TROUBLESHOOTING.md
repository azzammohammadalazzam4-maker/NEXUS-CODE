# API Troubleshooting

Diagnose with:

```bash
nexus doctor                     # interpreter, credential backend, DB, resources, counts
nexus config show                # effective settings and whether an API token is set
nexus providers list             # configured providers
nexus models list                # registered models and capabilities
nexus providers test <id>        # real connection test with latency
```

## Connection statuses and what they mean

`nexus providers test` (and `POST /providers/{id}/test`) returns one of:

| Status | Meaning | Typical fix |
|--------|---------|-------------|
| `connected` | A real minimal request succeeded | — |
| `auth_failed` | `401`/`403` from the provider | Re-enter the key; check the account |
| `invalid_endpoint` | Endpoint validation failed | Fix `--base-url`; see SSRF rules below |
| `model_not_found` | Model/endpoint missing (`404`, or `400` mentioning the model) | Refresh models or pick a valid default |
| `rate_limited` | Provider returned `429` | Wait, lower concurrency, add a fallback |
| `network_error` | Connection/transport failure | Check connectivity, proxy, DNS |
| `timeout` | Request exceeded the timeout | Raise `--timeout`; check local server |
| `untested` | Provider is disabled | Enable it first |
| `unknown_error` | Anything else | Read the message |

A provider is **never** reported connected just because a key was entered.

## "No compatible model could execute the request"

The router found no candidate satisfying the required capabilities and policy.
Check:

- Is the provider **enabled**? (`nexus providers list`)
- Are models **refreshed**? (`nexus models refresh <id>`)
- Do the required capabilities exist? (`nexus models list`) — remember capabilities
  are only declared when actually supported; Ollama/llama.cpp do not declare tool
  calling unless you add `--capability tool_calling`.
- Are you in `local_only` / `cloud_only` mode that excludes the only models?
- Is `allow_cloud_providers` disabled?

`POST /routing/decision` returns an explanation of the decision, and the error
message names the missing capabilities.

## "Local-only mode is enabled; cloud provider requests are blocked"

Expected behaviour when `local_only` is on. Either disable it
(`nexus config set local_only false`), choose `--mode local_only` only when you
have a local model, or register a working local provider. NEXUS will not silently
fall back to the cloud.

## "Endpoint resolves to a private/internal address and is blocked"

The SSRF guard rejected a custom endpoint that points at a private/link-local/
reserved address. Options:

- Use the correct public HTTPS endpoint.
- If the target really is local, register it as a local provider (`--local` for
  Ollama/llama.cpp; custom local servers must be marked local).

## "Non-local endpoints must use HTTPS"

Plain `http://` is allowed only for local hosts. Use `https://` for any remote
provider.

## Credential store warnings

If `nexus doctor` shows `credential-store` as **warn**, no OS credential backend
was found and NEXUS fell back to an encrypted local file (encrypted at rest, but
the key is local). Install/enable a keyring backend (e.g. Secret Service on Linux)
for true OS-level storage. Secrets still never enter SQLite, JSON or logs.

## Provider stored but generation fails

- Run `nexus providers test <id>` — the failure class tells you where to look.
- `401`/`403` → key/account problem (`auth_failed`).
- `429` → rate limit; lower `agent_concurrency` or add a fallback provider.
- `timeout` → raise `--timeout`; verify a local server is running.
- Repeated `5xx` → the router retries with backoff and may switch to a compatible
  fallback model (watch for a `provider.fallback` event); permanent auth errors are
  not retried.

## API returns 403 / 401

- `401` → missing/invalid `Authorization: Bearer` token.
- `403` → no token configured **and** the client is not on loopback. Set
  `NEXUS_API_TOKEN` or call from `127.0.0.1`.

## Tasks never cancel

`POST /tasks/{run_id}/cancel` only works for a run that is still in flight and was
started with an explicit `run_id`. Because `POST /tasks` is synchronous, start it
from a background task (or a separate connection) before cancelling. Cancelling an
unknown or already-finished run returns `404`.

## Costs look wrong / are zero

Cost is an **estimate** from the model's declared pricing only. If a model has no
declared pricing, cost is stored as unknown (shown as `0` in aggregates). Set
pricing explicitly:

```bash
nexus models set <provider>/<model> --input-price 0.0005 --output-price 0.0015
```

NEXUS never claims to know your actual billed amount.

## Events stream is empty

`GET /events` relays the engine event bus; it only emits events while work is
running. Ensure at least one task/generation is in progress and that your client
handles SSE framing (`event:` / `data:` lines).
