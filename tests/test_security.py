"""Security tests: redaction, endpoint policy, permissions and secret storage."""

from __future__ import annotations

from pathlib import Path

import pytest

from nexus.security.permissions import (
    PermissionSet,
    check_read,
    check_write,
    is_dangerous_command,
    permission_set_for,
)
from nexus.security.policy import enforce_local_only, is_local_host, validate_endpoint
from nexus.security.redaction import mask_secret, redact_headers, redact_mapping, redact_text
from nexus.security.secrets import fetch_secret, store_secret
from nexus.shared.errors import EndpointNotAllowedError, LocalOnlyViolation, PermissionDenied
from nexus.shared.types import ExecutionMode


# --------------------------------------------------------------------------- #
# Redaction
# --------------------------------------------------------------------------- #
def test_mask_secret_never_reveals_full_value():
    assert mask_secret("sk-abcdefghijklmnop") == "sk-a...mnop"
    assert mask_secret("short") == "*****"
    assert mask_secret(None) == ""


def test_redact_text_handles_known_credential_shapes():
    text = "key=sk-abcdefghijklmnopqrstuvwxyz and Bearer abcdef123456"
    redacted = redact_text(text)
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in redacted
    assert "abcdef123456" not in redacted
    assert "[REDACTED]" in redacted


def test_redact_mapping_masks_sensitive_fields():
    result = redact_mapping({"api_key": "secret-value", "name": "ok", "nested": {"token": "abc"}})
    assert result["api_key"] != "secret-value"
    assert result["nested"]["token"] != "abc"
    assert result["name"] == "ok"


def test_redact_headers_masks_authorization():
    out = redact_headers({"Authorization": "Bearer supersecrettoken", "Content-Type": "application/json"})
    assert "supersecrettoken" not in out["Authorization"]
    assert out["Content-Type"] == "application/json"


# --------------------------------------------------------------------------- #
# Endpoint policy / SSRF
# --------------------------------------------------------------------------- #
def test_validate_endpoint_requires_https_for_remote():
    with pytest.raises(EndpointNotAllowedError):
        validate_endpoint("http://api.example.com/v1")


def test_validate_endpoint_allows_http_for_localhost():
    assert validate_endpoint("http://localhost:11434/v1") == "http://localhost:11434/v1"


def test_validate_endpoint_blocks_internal_ip():
    with pytest.raises(EndpointNotAllowedError):
        validate_endpoint("https://10.0.0.5/v1")


def test_validate_endpoint_allows_internal_when_explicit():
    assert validate_endpoint("https://10.0.0.5/v1", allow_internal=True) == "https://10.0.0.5/v1"


def test_is_local_host_detection():
    assert is_local_host("localhost")
    assert is_local_host("127.0.0.1")
    assert is_local_host("::1")
    assert not is_local_host("api.openai.com")


def test_enforce_local_only_blocks_cloud():
    with pytest.raises(LocalOnlyViolation):
        enforce_local_only(is_local=False, local_only=True)
    enforce_local_only(is_local=True, local_only=True)  # local is fine


# --------------------------------------------------------------------------- #
# Permissions
# --------------------------------------------------------------------------- #
def test_dangerous_command_detection():
    assert is_dangerous_command("rm -rf /") is not None
    assert is_dangerous_command("shutdown -h now") is not None
    assert is_dangerous_command("git status") is None


def test_restricted_mode_scopes_file_access(tmp_path: Path):
    perms = permission_set_for(ExecutionMode.RESTRICTED, tmp_path)
    inside = tmp_path / "src" / "main.py"
    check_write(perms, inside)  # allowed
    with pytest.raises(PermissionDenied):
        check_write(perms, tmp_path.parent / "outside.py")


def test_sandboxed_mode_is_read_only(tmp_path: Path):
    perms = permission_set_for(ExecutionMode.SANDBOXED, tmp_path)
    with pytest.raises(PermissionDenied):
        check_write(perms, tmp_path / "x.txt")
    check_read(perms, tmp_path / "x.txt")  # reading is allowed


def test_path_traversal_is_blocked(tmp_path: Path):
    perms = permission_set_for(ExecutionMode.RESTRICTED, tmp_path)
    with pytest.raises(PermissionDenied):
        check_read(perms, tmp_path / ".." / "escape.txt")


# --------------------------------------------------------------------------- #
# Secret storage
# --------------------------------------------------------------------------- #
def test_secrets_round_trip_through_store(secret_store):
    ref = "provider:openai"
    store_secret(ref, "sk-secret-value-123456")
    assert fetch_secret(ref) == "sk-secret-value-123456"
    assert secret_store.get(ref) == "sk-secret-value-123456"


def test_secret_store_is_not_disk_or_db(runtime, register_provider, secret_store):
    """The API key must live in the credential store, never in SQLite."""
    register_provider("openai", api_key="sk-test-abcd1234")
    config_row = runtime.db.query_one("SELECT * FROM model_providers WHERE id = ?", ("openai",))
    # The stored config only references the secret; the value itself is absent.
    assert config_row["api_key_ref"] == "provider:openai"
    serialized = " ".join(str(v) for v in config_row.values())
    assert "sk-test-abcd1234" not in serialized
    assert secret_store.get("provider:openai") == "sk-test-abcd1234"
