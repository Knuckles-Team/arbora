"""Who on this computer is the local person in the mode without sign-in.

A loopback address proves nothing: every program and every account on the computer
reaches it. A serving start writes a new random secret that only its own user can
read. A request proves itself with that secret, or with the session value arbora's
own page got for a one-time code. Nothing here logs a secret, a code or a value.
"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import secrets
import stat
import time
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import platformdirs
from filelock import FileLock, Timeout

__all__ = [
    "LocalAccess",
    "LocalSecretRequired",
    "access_dir",
    "bearer_for",
    "issue_code",
    "secret_for",
]

#: Request header carrying the page's own session value.
PAGE_HEADER = "x-arbora-page-session"
CODE_TTL_S = 300
_MAX_CODES = 3
_MAX_PAGES = 16


class LocalSecretRequired(PermissionError):
    """The request proves neither the local secret nor a page session."""

    code = "LOCAL_SECRET_REQUIRED"


#: The web page's port setting and its default; the page listener takes the codes.
WEB_UI_PORT_ENV = "ARBORA_WEBUI_PORT"
DEFAULT_WEB_UI_PORT = 8080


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


def secret_for(url: str, directory: Path | None = None) -> str:
    """The local secret for arbora's own clients, or ``""``.

    Only for a literal loopback address, and only the file of exactly its port: the
    secret is never sent anywhere else.
    """
    try:
        parsed = urlsplit(url)
        local = ipaddress.ip_address(parsed.hostname or "").is_loopback
        port = parsed.port
    except ValueError:
        return ""
    if not local or port is None:
        return ""
    path = (directory or access_dir()) / f"secret-{port}"
    try:
        return path.read_text(encoding="ascii")
    except OSError:
        return ""


def bearer_for(url: str, given: str) -> str:
    """The token a client of ``url`` sends: the given one, else the local secret."""
    return given or secret_for(url)


def _remove_if_own(path: Path, secret: str) -> None:
    try:
        if path.read_text(encoding="ascii") == secret:
            path.unlink()
    except FileNotFoundError:
        return


class LocalAccess:
    """The secret, codes and page sessions of one serving process."""

    def __init__(self, port: int, directory: Path | None = None) -> None:
        self._directory = directory or access_dir()
        self._ports = [port]
        self._secret = secrets.token_urlsafe(32)
        self._pages: dict[str, None] = {}
        self._locks: list[FileLock] = []
        _private_dir(self._directory)
        self._claim(port)

    @property
    def secret_path(self) -> Path:
        return self._directory / f"secret-{self._ports[0]}"

    def also_serve(self, port: int) -> None:
        """A second listener of this process shares the secret, codes and sessions."""
        if port not in self._ports:
            self._claim(port)
            self._ports.append(port)

    def _claim(self, port: int) -> None:
        """Write the secret of ``port``, unless another process serves it.

        Codes left from an earlier start are dropped with the earlier secret.
        """
        lock = FileLock(self._directory / f"lock-{port}")
        try:
            lock.acquire(blocking=False)
        except Timeout:
            raise PermissionError(
                f"Another arbora already serves port {port}"
            ) from None
        self._locks.append(lock)
        for old in _codes(self._directory, port).iterdir():
            old.unlink(missing_ok=True)
        _write_private(self._directory / f"secret-{port}", self._secret)

    def remove(self) -> None:
        """Remove this process's own secret files; another instance keeps its own."""
        for port in self._ports:
            _remove_if_own(self._directory / f"secret-{port}", self._secret)
        for lock in self._locks:
            lock.release()
        self._locks.clear()

    def _take_code(self, code: str) -> float:
        """Use up the code of any of this process's listeners; return its age."""
        for port in self._ports:
            entry = _codes(self._directory, port) / _digest(code)
            try:
                age = time.time() - entry.stat().st_mtime
                entry.unlink()
            except FileNotFoundError:
                continue
            return age
        raise LocalSecretRequired("The code is unknown or was used")

    def redeem(self, code: str) -> str:
        """Exchange an unused, unexpired code for a new page session value."""
        if self._take_code(code) > CODE_TTL_S:
            raise LocalSecretRequired("The code has expired")
        value = secrets.token_urlsafe(32)
        self._pages[value] = None
        while len(self._pages) > _MAX_PAGES:
            del self._pages[next(iter(self._pages))]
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
