"""Secret masking and log redaction.

Rules that apply platform-wide:
* API keys are never shown in full in the UI, CLI, logs or API responses.
* Only a short, non-identifying prefix/suffix may be displayed.
* Known key shapes and sensitive header/field names are redacted from text.
"""

from __future__ import annotations

import re

SENSITIVE_HEADERS = {
    "authorization",
    "x-api-key",
    "api-key",
    "x-goog-api-key",
    "proxy-authorization",
    "cookie",
    "set-cookie",
}

SENSITIVE_FIELDS = {
    "api_key",
    "apikey",
    "api-key",
    "secret",
    "token",
    "password",
    "access_token",
    "refresh_token",
    "client_secret",
    "private_key",
}

# Regexes for common credential shapes. Order matters (specific first).
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai", re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}\b")),
    ("anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{10,}\b")),
    ("google", re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b")),
    ("google_oauth", re.compile(r"\bya29\.[0-9A-Za-z_\-]+")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}")),
    ("aws", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("generic_hex", re.compile(r"\b[0-9a-f]{32,}\b")),
]


def mask_secret(value: str | None) -> str:
    """Return a safe display form of a secret (never the full value)."""
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def redact_text(text: str) -> str:
    """Redact any credential-like substrings found in ``text``."""
    if not text:
        return text
    redacted = text
    for _name, pattern in _PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    # Redact values following explicit sensitive field names:  api_key=xxxx
    field_re = re.compile(
        r"(?i)(" + "|".join(re.escape(f) for f in SENSITIVE_FIELDS) + r")\s*[:=]\s*[\"']?([^\s\"',}]+)"
    )
    redacted = field_re.sub(lambda m: f"{m.group(1)}=[REDACTED]", redacted)
    return redacted


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    """Return a copy of ``headers`` with sensitive values masked."""
    out: dict[str, str] = {}
    for key, value in headers.items():
        if key.lower() in SENSITIVE_HEADERS:
            out[key] = mask_secret(value)
        else:
            out[key] = value
    return out


def redact_mapping(data: dict) -> dict:
    """Recursively redact sensitive field names in a mapping."""
    result: dict = {}
    for key, value in data.items():
        if isinstance(key, str) and key.lower() in SENSITIVE_FIELDS:
            result[key] = mask_secret(str(value)) if value else value
        elif isinstance(value, dict):
            result[key] = redact_mapping(value)
        elif isinstance(value, list):
            result[key] = [redact_mapping(v) if isinstance(v, dict) else v for v in value]
        elif isinstance(value, str):
            result[key] = redact_text(value)
        else:
            result[key] = value
    return result
