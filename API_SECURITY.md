# API Security

This document describes the security controls that are **actually implemented**
for the provider infrastructure. They live mainly in `nexus/security/`
(`secrets.py`, `redaction.py`, `policy.py`) and `nexus/apps/api/main.py`.

## 1. OS credential storage

API keys are stored in the operating-system credential manager through `keyring`:

- Windows — Credential Manager
- macOS — Keychain
- Linux — Secret Service (e.g. GNOME Keyring)

The provider row in SQLite stores only an opaque reference (`api_key_ref`, e.g.
`provider:openai`); the secret itself is never written to SQLite, JSON config or
logs.

**Fallback:** when no OS backend is available, NEXUS falls back to a
Fernet-encrypted file under `NEXUS_HOME`. This is encrypted at rest but the key
file sits next to the ciphertext, so `SecretStore.is_secure()` returns `False` and
`nexus doctor` reports the warning. It is explicitly **not** equivalent to OS
credential storage.

**Environment secrets (CI):** a secret may be provided as an environment variable
named `NEXUS_SECRET__<REF>` (the reference upper-cased with `:`, `-`, `/` mapped
to `_`). Values are read at request time and never logged.

## 2. Secret masking and log redaction

`nexus/security/redaction.py`:

- `mask_secret` shows at most a 4-character prefix and suffix (`sk-a…x9z1`); short
  values are fully starred.
- `redact_text` removes credential-shaped strings (OpenAI `sk-…`, Anthropic
  `sk-ant-…`, Google `AIza…`, `ya29.…`, AWS `AKIA…`, bearer tokens, long hex) and
  the values of sensitive field names (`api_key=…`).
- `redact_headers` masks `authorization`, `x-api-key`, `api-key`,
  `x-goog-api-key`, `cookie`, etc.
- `redact_mapping` recursively redacts sensitive keys in dictionaries.
- The event bus redacts event payloads before subscribers receive them.

The CLI never echoes entered keys, and API responses never include the raw key.

## 3. Secure transport and endpoint validation

`validate_endpoint` (`nexus/security/policy.py`) enforces:

- Scheme must be `http` or `https`.
- **HTTPS is required for any non-local host.** Plain `http` is allowed only for
  local hosts (`localhost`, `127.0.0.1`, `::1`, `*.localhost`, `*.local`,
  `host.docker.internal`).
- The URL must contain a host component.

## 4. SSRF protection (custom endpoints)

Custom endpoints must not be able to reach arbitrary internal network resources:

- If the host is a literal IP, it is checked directly.
- If it is a hostname, it is resolved via `socket.getaddrinfo` and every resolved
  address is checked.
- Loopback is allowed (explicitly local). Private, link-local, reserved,
  multicast and unspecified addresses are **blocked** unless the provider is
  marked local (`allow_internal=True`).

A blocked target raises `EndpointNotAllowedError` with the offending host in the
details.

## 5. Local-only enforcement

- The router filters out non-local models when `local_only` is set (globally,
  via `NEXUS_LOCAL_ONLY`, or via `--mode local_only`).
- `enforce_local_only` raises `LocalOnlyViolation` if a cloud execution slips
  through anyway.
- If only cloud models are available and local-only is on, NEXUS explains that no
  local model is available rather than silently sending the request to the cloud.

## 6. Source sharing policy

`source_sharing_allowed(local_only, is_local, allow_cloud)` decides whether
project source may be sent to the selected provider:

- Local models always allow it (the data never leaves the machine).
- Cloud models require both `allow_cloud_providers` and *not* `local_only`.

## 7. Request timeouts

Every adapter uses a configured timeout (`ProviderConfig.timeout`, default 60s);
connection tests use `min(timeout, 30s)`. Timeouts are surfaced as a
`timeout` connection status and a retryable `ProviderTimeoutError` during
generation.

## 8. Access control for the NEXUS public API

`require_auth` (`nexus/apps/api/main.py`):

- If an API token is configured (`NEXUS_API_TOKEN` or `api_token` in config),
  every protected route requires `Authorization: Bearer <token>` and the token is
  compared with `secrets.compare_digest` (constant-time).
- If **no** token is configured, protected routes accept **loopback clients only**
  (`127.0.0.1`, `::1`, `localhost`); remote access is refused with `403`.

The NEXUS API token is independent of provider keys: **provider keys are never
exposed through the NEXUS API**.

## 9. Secure deletion

Removing a provider (`nexus providers remove`, `DELETE /providers/{id}`) deletes
its credential from the secret store (`delete_secret`) in addition to its config
and models. Whether deletion is *physical* depends on the OS backend; `keyring`
deletes the entry, and the encrypted-file fallback removes the key from the store.

## 10. Reporting a problem

See `API_TROUBLESHOOTING.md` for diagnosis, and `SECURITY_DESIGN.md` for the
project-wide threat model.
