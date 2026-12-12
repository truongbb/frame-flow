"""OS keychain access behind a small protocol so tests never touch the real keychain."""

from __future__ import annotations

import threading
from typing import Protocol


class KeyStore(Protocol):
    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


class KeyringKeyStore:
    """macOS Keychain / Windows Credential Manager through the keyring package."""

    SERVICE = "FrameFlow"

    def get(self, name: str) -> str | None:
        import keyring

        return keyring.get_password(self.SERVICE, name)

    def set(self, name: str, value: str) -> None:
        import keyring

        keyring.set_password(self.SERVICE, name, value)

    def delete(self, name: str) -> None:
        import keyring
        from keyring.errors import PasswordDeleteError

        try:
            keyring.delete_password(self.SERVICE, name)
        except PasswordDeleteError:
            pass


class MemoryKeyStore:
    """Dict-backed key store for tests."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> str | None:
        with self._lock:
            return self._values.get(name)

    def set(self, name: str, value: str) -> None:
        with self._lock:
            self._values[name] = value

    def delete(self, name: str) -> None:
        with self._lock:
            self._values.pop(name, None)
