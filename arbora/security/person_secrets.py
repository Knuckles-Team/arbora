"""Secrets that a person hands to arbora (ARBORA-A2A-R013.6).

The value goes to the vault where the installation has one, else to a file of mode 0600 in
the data folder. Outside this module only its handle is known. A handle is read for its own
person alone, by the same rule as every other reference (ARBORA-IDENTITY-R064).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any, Protocol

from arbora.core.environment import read_env
from arbora.security.named_secrets import of_person, read_named

__all__ = ["PersonSecrets", "SecretPlace", "secret_place"]

_SCHEME = "secret://"
_MOUNT = "own"


class SecretPlace(Protocol):
    """What the vault backend and the files have in common."""

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...

    def delete(self, key: str) -> bool: ...


class _Files:
    """One file of mode 0600 for each secret; its name says nothing about the person."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, key: str) -> Path:
        return self._root / hashlib.sha256(key.encode()).hexdigest()

    def get(self, key: str) -> str | None:
        with suppress(FileNotFoundError):
            return self._path(key).read_text(encoding="utf-8")
        return None

    def set(self, key: str, value: str) -> None:
        path = self._path(key)
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        part = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
        handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(value)
        part.replace(path)

    def delete(self, key: str) -> bool:
        with suppress(FileNotFoundError):
            self._path(key).unlink()
            return True
        return False


def secret_place() -> SecretPlace:
    """The vault where ``SECRETS_VAULT_URL`` names one, else the files of this volume."""
    if str(read_env("SECRETS_VAULT_URL") or "").strip():
        from arbora.security.secrets import create_secrets_client

        return create_secrets_client().backend
    from arbora.core.settings import data_dir

    return _Files(data_dir() / "identity" / "people")


class PersonSecrets:
    """Keep, read and drop what one person handed in."""

    def __init__(self, place: Callable[[], SecretPlace] = secret_place) -> None:
        self._place = place

    def keep(self, owner: str, value: Mapping[str, Any], handle: str = "") -> str:
        """Keep ``value`` for ``owner`` and give its handle; ``handle`` is replaced."""
        folder = "/".join(of_person(owner).folder)
        handle = handle or f"{_SCHEME}{_MOUNT}/{folder}/{secrets.token_hex(16)}"
        text = json.dumps(dict(value))
        read_named(handle, of_person(owner), lambda own: self._write(own, text))
        return handle

    def read(self, owner: str, handle: str) -> dict[str, Any]:
        """What ``owner`` kept under ``handle``; empty when it is gone."""
        kept = read_named(handle, of_person(owner), self._read)
        return dict(json.loads(kept)) if kept else {}

    def drop(self, owner: str, handle: str) -> None:
        """Forget it, once nothing needs it any more."""
        read_named(handle, of_person(owner), self._delete)

    def _write(self, handle: str, text: str) -> None:
        self._place().set(_key(handle), text)

    def _read(self, handle: str) -> str | None:
        return self._place().get(_key(handle))

    def _delete(self, handle: str) -> bool:
        return self._place().delete(_key(handle))


def _key(handle: str) -> str:
    """The key in the store: the handle without its scheme and mount."""
    return handle.removeprefix(f"{_SCHEME}{_MOUNT}/")
