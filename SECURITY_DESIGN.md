# NEXUS CODE — Security Design

NEXUS CODE executes real commands and modifies real files, so security is a
first-class concern. This document describes the threat model and the controls
that are actually implemented.

## 1. Assets

- Provider API keys and other credentials.
- User project source code.
- Execution integrity of the user's machine.

## 2. Threat model & controls

| Threat | Control | Location |
|--------|---------|----------|
| API keys leaked in DB/JSON/logs/Git | Secrets stored only in the OS credential manager; SQLite stores only an opaque `api_key_ref`; logs pass through a redaction filter | `security/secrets.py`, `security/redaction.py`, `core/logging_setup.py` |
| Keys displayed in UI/CLI/API | Credentials are masked (`sk-...abcd`) everywhere; `redact_mapping` scrubs responses | `security/redaction.py` |
| Path traversal / writing outside the project | `ensure_path_in_scope` resolves paths and rejects anything outside the configured scope | `security/permissions.py` |
| Destructive shell commands | Dangerous-pattern detection; such commands raise `PermissionDenied` and require explicit approval; sandboxed mode disables the shell | `security/permissions.py` |
| SSRF via custom endpoints | `validate_endpoint` requires HTTPS for non-local hosts and blocks private/link-local/reserved addresses unless explicitly authorised | `security/policy.py` |
| Source code sent to a cloud provider without consent | `source_sharing_allowed` gates cloud transmission; local-only mode raises `LocalOnlyViolation` | `security/policy.py` |
| Secret leakage in API responses / SDK objects | The Public API never returns secrets; SDK models omit secret fields | `apps/api`, `sdk/` |
| Credential removal | `SecretStore.delete` removes the entry from the OS store | `security/secrets.py` |

## 3. Execution modes

| Mode | Filesystem | Shell | Network | Notes |
|------|-----------|-------|---------|-------|
| `trusted` | unrestricted | allowed | allowed | danger patterns still require approval |
| `restricted` (default) | project-scoped | allowed (safe commands), dangerous gated | allowed | recommended default |
| `sandboxed` | read-only | disabled | disabled | used when a container sandbox is available |

## 4. Secret storage backends

1. **OS credential manager** (primary) via `keyring`: Windows Credential Manager,
   macOS Keychain, Linux Secret Service. `is_secure()` → `True`.
2. **Encrypted file** (fallback) — Fernet-encrypted file under `NEXUS_HOME`. The
   key file sits beside the ciphertext, so this is *not* OS-equivalent;
   `is_secure()` → `False` and a warning is surfaced to the user/CLI.

Environment-variable secrets (`NEXUS_SECRET__<REF>`) are supported for CI and
development and are never written to logs.

## 5. Log redaction

`RedactionFilter` rewrites every log record through `redact_text`, matching known
key shapes (`sk-…`, `sk-ant-…`, `AIza…`, AWS keys, `Bearer …`) and
`sensitive_field=value` forms. Sensitive HTTP headers are masked by
`redact_headers`.

## 6. Honest limitations

- `sandboxed` mode is enforced by NEXUS policy; NEXUS does not claim OS-level
  isolation when a process runs directly on the host.
- The fallback file secret store is encrypted at rest but its key is stored
  locally; it is not equivalent to the OS credential manager.
- SSRF protection validates the target host at request time; DNS rebinding
  protections rely on resolving the host before connecting.
