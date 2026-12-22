"""Who on this computer is the local person in the mode without sign-in.

A loopback address proves nothing: every program and every account on the computer
reaches it. A serving start writes a new random secret that only its own user can
read. A request proves itself with that secret, or with the session value arbora's
own page got for a one-time code. Nothing here logs a secret, a code or a value.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
import time
from collections.abc import Mapping
from pathlib import Path

import platformdirs

__all__ = ["LocalAccess", "LocalSecretRequired", "access_dir", "issue_code"]

#: Request header carrying the page's own session value.
PAGE_HEADER = "x-arbora-page-session"
CODE_TTL_S = 300
_MAX_CODES = 3


class LocalSecretRequired(PermissionError):
    """The request proves neither the local secret nor a page session."""

    code = "LOCAL_SECRET_REQUIRED"


def access_dir() -> Path:
    return Path(platformdirs.user_data_dir("arbora")) / "access"


def _private_dir(path: Path) -> Path:
    """``path`` owned by this user with no rights for anybody else, or a refusal."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix":
        info = path.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError(
                f"{path} must be a directory of this user with mode 0700"
            )
    return path


def _write_private(path: Path, text: str) -> None:
    path.unlink(missing_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(text)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _codes(directory: Path, port: int) -> Path:
    return _private_dir(_private_dir(directory) / f"codes-{port}")


def issue_code(port: int, directory: Path | None = None) -> str:
    """A code the running service on ``port`` accepts once, for a few minutes."""
    directory = directory or access_dir()
    if not (directory / f"secret-{port}").is_file():
        raise FileNotFoundError(f"arbora is not serving on port {port}")
    codes = _codes(directory, port)
    unused = sorted(codes.iterdir(), key=lambda item: item.stat().st_mtime_ns)
    for old in unused[: max(0, len(unused) - _MAX_CODES + 1)]:
        old.unlink(missing_ok=True)
    code = secrets.token_urlsafe(24)
    _write_private(codes / _digest(code), "")
    return code


class LocalAccess:
    """The secret, codes and page sessions of one serving process."""

    def __init__(self, port: int, directory: Path | None = None) -> None:
        self._directory = directory or access_dir()
        self._port = port
        self._secret = secrets.token_urlsafe(32)
        self._pages: set[str] = set()
        _private_dir(self._directory)
        _write_private(self.secret_path, self._secret)

    @property
    def secret_path(self) -> Path:
        return self._directory / f"secret-{self._port}"

    def remove(self) -> None:
        """Remove this process's own secret file; another instance keeps its own."""
        try:
            if self.secret_path.read_text(encoding="ascii") == self._secret:
                self.secret_path.unlink()
        except FileNotFoundError:
            return

    def redeem(self, code: str) -> str:
        """Exchange an unused, unexpired code for a new page session value."""
        entry = _codes(self._directory, self._port) / _digest(code)
        try:
            age = time.time() - entry.stat().st_mtime
            entry.unlink()
        except FileNotFoundError:
            raise LocalSecretRequired("The code is unknown or was used") from None
        if age > CODE_TTL_S:
            raise LocalSecretRequired("The code has expired")
        value = secrets.token_urlsafe(32)
        self._pages.add(value)
        return value

    def admit(self, headers: Mapping[str, str]) -> str:
        """``"secret"`` or ``"page"`` for a request that proves itself."""
        presented = headers.get("authorization", "")
        if presented and secrets.compare_digest(
            presented.encode(), f"Bearer {self._secret}".encode()
        ):
            return "secret"
        page = headers.get(PAGE_HEADER, "")
        if not presented and any(
            secrets.compare_digest(page.encode(), known.encode())
            for known in self._pages
        ):
            return "page"
        raise LocalSecretRequired("The local secret is required")
