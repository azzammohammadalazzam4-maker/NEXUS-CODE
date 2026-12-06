"""Secure credential storage.

Primary backend: the operating-system credential manager (Windows Credential
Manager, macOS Keychain, Secret Service on Linux) accessed through ``keyring``.

Fallback backend: a Fernet-encrypted file under ``NEXUS_HOME``. This fallback is
*not* equivalent to OS credential storage (the key file sits next to the
ciphertext), so :meth:`SecretStore.is_secure` reports ``False`` and callers must
surface that to the user. Secrets are never written to SQLite, JSON config or
logs.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path

from nexus.core.config import paths
from nexus.security.redaction import mask_secret
from nexus.shared.errors import SecretStoreError

SERVICE_NAME = "nexus-code"
_ENV_PREFIX = "NEXUS_SECRET__"  # env-provided secrets: NEXUS_SECRET__<REF>


class SecretStore(ABC):
    """Abstract key/value store for provider credentials."""

    @abstractmethod
    def set(self, ref: str, value: str) -> None: ...

    @abstractmethod
    def get(self, ref: str) -> str | None: ...

    @abstractmethod
    def delete(self, ref: str) -> bool: ...

    @abstractmethod
    def backend_name(self) -> str: ...

    def is_secure(self) -> bool:
        """Whether this backend is OS-level secure credential storage."""
        return False


def _env_ref(ref: str) -> str:
    return _ENV_PREFIX + ref.upper().replace(":", "_").replace("-", "_").replace("/", "_")


class KeyringSecretStore(SecretStore):
    """Secrets stored in the OS credential manager via ``keyring``."""

    def __init__(self, service: str = SERVICE_NAME) -> None:
        import keyring  # imported lazily so the dependency is optional at import time

        self._keyring = keyring
        self._service = service
        # Force backend resolution now so a broken backend fails fast.
        self._keyring.get_keyring()

    def set(self, ref: str, value: str) -> None:
        try:
            self._keyring.set_password(self._service, ref, value)
        except Exception as exc:  # noqa: BLE001 - surface as our domain error
            raise SecretStoreError(f"Failed to store secret: {exc}") from exc

    def get(self, ref: str) -> str | None:
        env = os.environ.get(_env_ref(ref))
        if env:
            return env
        try:
            return self._keyring.get_password(self._service, ref)
        except Exception:  # noqa: BLE001
            return None

    def delete(self, ref: str) -> bool:
        try:
            self._keyring.delete_password(self._service, ref)
            return True
        except Exception:  # noqa: BLE001
            return False

    def backend_name(self) -> str:
        return f"keyring:{self._keyring.get_keyring().__class__.__name__}"

    def is_secure(self) -> bool:
        return True


class FileSecretStore(SecretStore):
    """Fernet-encrypted fallback store. Encrypted at rest, local key.

    This exists only for environments without an OS credential backend. It is
    explicitly reported as *not* secure-equivalent.
    """

    def __init__(self, home: Path | None = None) -> None:
        from cryptography.fernet import Fernet

        base = home or paths().home
        base.mkdir(parents=True, exist_ok=True)
        self._key_file = base / ".secret_key"
        self._data_file = base / "secrets.enc"
        if not self._key_file.exists():
            self._key_file.write_bytes(Fernet.generate_key())
            try:
                os.chmod(self._key_file, 0o600)
            except OSError:
                pass
        self._fernet = Fernet(self._key_file.read_bytes())

    def _read_all(self) -> dict[str, str]:
        import json

        if not self._data_file.exists():
            return {}
        try:
            return json.loads(self._fernet.decrypt(self._data_file.read_bytes()).decode("utf-8"))
        except Exception:  # noqa: BLE001 - corrupted store resets rather than crashes
            return {}

    def _write_all(self, data: dict[str, str]) -> None:
        import json

        blob = self._fernet.encrypt(json.dumps(data).encode("utf-8"))
        tmp = self._data_file.with_suffix(".tmp")
        tmp.write_bytes(blob)
        tmp.replace(self._data_file)

    def set(self, ref: str, value: str) -> None:
        data = self._read_all()
        data[ref] = value
        self._write_all(data)

    def get(self, ref: str) -> str | None:
        env = os.environ.get(_env_ref(ref))
        if env:
            return env
        return self._read_all().get(ref)

    def delete(self, ref: str) -> bool:
        data = self._read_all()
        if ref in data:
            del data[ref]
            self._write_all(data)
            return True
        return False

    def backend_name(self) -> str:
        return "encrypted-file(fallback)"

    def is_secure(self) -> bool:
        return False


_store: SecretStore | None = None
_backend_warning: str | None = None


def get_secret_store() -> SecretStore:
    """Return the process-wide secret store (keyring, falling back to file)."""
    global _store, _backend_warning
    if _store is not None:
        return _store
    try:
        _store = KeyringSecretStore()
    except Exception as exc:  # noqa: BLE001
        _backend_warning = (
            "No OS credential backend available; falling back to an encrypted local file. "
            f"Secrets are encrypted at rest but the key is stored locally. ({exc})"
        )
        _store = FileSecretStore()
    return _store


def set_secret_store(store: SecretStore | None) -> None:
    """Override the store (used by tests and the API layer)."""
    global _store
    _store = store


def backend_warning() -> str | None:
    return _backend_warning


def store_secret(ref: str, value: str) -> str:
    get_secret_store().set(ref, value)
    return mask_secret(value)


def fetch_secret(ref: str | None) -> str | None:
    if not ref:
        return None
    return get_secret_store().get(ref)


def delete_secret(ref: str) -> bool:
    return get_secret_store().delete(ref)
