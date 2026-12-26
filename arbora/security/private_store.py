"""A sealed file for the tokens of an installation that has no secret store (ARBORA-IDENTITY-R059.4).

The file and its key lie beside the local secret, readable for this user alone. A program
that runs as the same user can read both, as it can read the local secret. The seal keeps
the tokens out of a copy of the file, for example in a backup without the key.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from filelock import FileLock

from arbora.security.local_access import access_dir, private_dir

__all__ = ["STORE_FILE", "PrivateStore", "PrivateStoreRefused"]

STORE_FILE = "connected-accounts"
_KEY_FILE = "connected-accounts.key"
_NONCE = 12
_LOCK_WAIT_S = 10


class PrivateStoreRefused(PermissionError):
    """The file is not used. Nothing was changed or deleted."""

    code = "PERSISTENCE_FAILED"


def _own_only(info: os.stat_result) -> bool:
    """A plain file of this user that nobody else may read or write."""
    if os.name != "posix":
        return True
    mine = stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
    return mine and not info.st_mode & 0o077


def _read(path: Path) -> bytes | None:
    """The content of a private file, ``None`` when there is none; no link is followed."""
    try:
        handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PrivateStoreRefused(f"{path} can not be opened as a plain file") from exc
    with os.fdopen(handle, "rb") as file:
        if not _own_only(os.fstat(file.fileno())):
            raise PrivateStoreRefused(
                f"{path} must be a file of this user with mode 0600"
            )
        return file.read()


def _replace(path: Path, content: bytes) -> None:
    """Write ``path`` whole or not at all; a link in its place is replaced, not followed."""
    new = path.with_name(f"{path.name}.{secrets.token_hex(8)}.new")
    handle = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        new.replace(path)
    finally:
        new.unlink(missing_ok=True)


class PrivateStore:
    """The part of the secret store that the connected accounts use, over one file."""

    def __init__(self, directory: Path | None = None) -> None:
        self._directory = directory

    def _at(self, name: str) -> Path:
        try:
            return private_dir(self._directory or access_dir()) / name
        except PermissionError as exc:
            raise PrivateStoreRefused(str(exc)) from exc

    def _key(self, *, create: bool) -> bytes:
        path = self._at(_KEY_FILE)
        key = _read(path)
        if key is None and create:
            key = secrets.token_bytes(32)
            _replace(path, key)
        if key is None or len(key) != 32:
            raise PrivateStoreRefused(
                f"{self._at(STORE_FILE)} can not be opened: its key {path} is missing or damaged. "
                "Put the key back, or remove both files and connect the accounts again."
            )
        return key

    def _load(self) -> dict[str, str]:
        path = self._at(STORE_FILE)
        sealed = _read(path)
        if sealed is None:
            return {}
        cipher = AESGCM(self._key(create=False))
        try:
            text = cipher.decrypt(sealed[:_NONCE], sealed[_NONCE:], STORE_FILE.encode())
        except (InvalidTag, ValueError) as exc:
            raise PrivateStoreRefused(
                f"{path} can not be opened with the key of this installation"
            ) from exc
        return dict(json.loads(text))

    def _save(self, entries: dict[str, str]) -> None:
        cipher = AESGCM(self._key(create=True))
        nonce = secrets.token_bytes(_NONCE)
        text = json.dumps(entries).encode()
        sealed = nonce + cipher.encrypt(nonce, text, STORE_FILE.encode())
        _replace(self._at(STORE_FILE), sealed)

    def _change(self, key: str, value: str | None, when: Callable[[Any], bool]) -> bool:
        """Set or remove one entry if ``when`` holds for what is there now."""
        lock = FileLock(self._at(f"{STORE_FILE}.lock"), timeout=_LOCK_WAIT_S)
        with lock:
            entries = self._load()
            if not when(entries.get(key)):
                return False
            left = {name: text for name, text in entries.items() if name != key}
            self._save(left if value is None else {**left, key: value})
            return True

    def get(self, key: str) -> str | None:
        return self._load().get(key)

    look = get

    def set(self, key: str, value: str, **_metadata: Any) -> None:
        self._change(key, value, lambda _now: True)

    def set_if_absent(self, key: str, value: str, **_metadata: Any) -> bool:
        return self._change(key, value, lambda now: now is None)

    def compare_and_set(
        self, key: str, expected: str | None, value: str, **_metadata: Any
    ) -> bool:
        return self._change(key, value, lambda now: now == expected)

    def delete(self, key: str) -> bool:
        return self._change(key, None, lambda now: now is not None)
