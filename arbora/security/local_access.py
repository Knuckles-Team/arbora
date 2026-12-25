"""Who on this computer is the local person in the mode without sign-in.

A loopback address proves nothing: every program and every account on the computer
reaches it. Each installation has one random secret per serving port, in a file only
its own user can read; deleting the file renews it at the next start. A request
proves itself with that secret, or with the session value arbora's own page got for a
one-time code. Nothing here logs a secret, a code or a value.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import secrets
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import platformdirs
from filelock import FileLock, Timeout

__all__ = [
    "LocalAccess",
    "LocalSecretRequired",
    "ServedPage",
    "access_dir",
    "client_ports",
    "bearer_for",
    "code_unused",
    "forward_page",
    "issue_code",
    "secret_for",
    "served_pages",
    "serving",
    "stored_secret",
]

#: Request header carrying the page's own session value.
PAGE_HEADER = "x-arbora-page-session"
CODE_TTL_S = 300
_MAX_CODES = 3
_MAX_PAGES = 16
#: A page that nobody used for this long has to be opened again. The engine ends the
#: session of a signed-in person with the same rights after the same time.
PAGE_IDLE_S = 60 * 60
#: And after this long in any case, again as the engine does it.
PAGE_ABSOLUTE_S = 12 * 60 * 60


@dataclass(slots=True)
class _PageSession:
    """One session of the page, and what shows that a person is there."""

    begun: float
    used: float
    #: What the page has asked already; asking it again may be its timer.
    asked: set[str] = field(default_factory=set)

    def ended(self, now: float) -> bool:
        return now - self.used >= PAGE_IDLE_S or now - self.begun >= PAGE_ABSOLUTE_S

    def note(self, now: float, repeated: str) -> None:
        """Keep the session for another while, unless a timer may have sent this."""
        if repeated in self.asked:
            return
        self.used = now
        if repeated:
            self.asked.add(repeated)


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


def stored_secret(path: Path) -> str:
    """The secret in ``path``, or ``""``; refused when anyone else can read it."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ""
    if os.name == "posix" and (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError(
            f"{path} must be a file of this user with mode 0600; delete it to renew it"
        )
    return path.read_text(encoding="ascii").strip()


def serving(port: int, directory: Path | None = None) -> bool:
    """Whether a process of this installation serves ``port`` now."""
    path = (directory or access_dir()) / f"lock-{port}"
    if not path.is_file():
        return False
    probe = FileLock(path)
    try:
        probe.acquire(blocking=False)
    except Timeout:
        return True
    probe.release()
    return False


@dataclass(frozen=True, slots=True)
class ServedPage:
    """The page of one running arbora, as that process wrote it down."""

    port: int
    #: Every port of the process; the client's port is one of them, where there is one.
    ports: tuple[int, ...]
    #: Whether it is the whole web interface, and not only the page for decisions.
    full: bool


def _read_page(path: Path) -> ServedPage | None:
    try:
        said = json.loads(stored_secret(path) or "null")
        return ServedPage(int(said["port"]), tuple(said["ports"]), bool(said["full"]))
    except (OSError, TypeError, KeyError, ValueError):
        return None


def served_pages(directory: Path | None = None) -> list[ServedPage]:
    """The page of each arbora of this user that runs now."""
    directory = directory or access_dir()
    found = map(_read_page, sorted(directory.glob("page-*")))
    return [page for page in found if page and serving(page.port, directory)]


def _remove_port(directory: Path, port: int) -> None:
    """Nobody comes back to a port that was free by chance: keep nothing of it."""
    codes = _codes(directory, port)
    for left in codes.iterdir():
        left.unlink(missing_ok=True)
    codes.rmdir()
    for kind in ("secret", "page", "lock"):
        (directory / f"{kind}-{port}").unlink(missing_ok=True)


def _remove_page(directory: Path, page: ServedPage | None) -> None:
    if page is not None and not page.full:
        _remove_port(directory, page.port)


def client_ports(directory: Path | None = None) -> list[int]:
    """The ports of this user's running arboras that take a client, without the pages."""
    directory = directory or access_dir()
    known = {int(path.name.partition("-")[2]) for path in directory.glob("secret-*")}
    pages = {page.port for page in served_pages(directory)}
    return sorted(port for port in known - pages if serving(port, directory))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def forward_page(port: int, url: str) -> Path:
    """A page only this user can read that sends the browser on to ``url``.

    A browser is started with this file's name, so a code never stands on a command
    line, which other users of the computer can read.
    """
    path = _private_dir(access_dir()) / f"open-{port}.html"
    _write_private(
        path, f'<!doctype html><meta http-equiv="refresh" content="0;url={url}">\n'
    )
    return path


def _codes(directory: Path, port: int) -> Path:
    return _private_dir(_private_dir(directory) / f"codes-{port}")


def issue_code(port: int, directory: Path | None = None) -> str:
    """A code the running service on ``port`` accepts once, for a few minutes."""
    directory = directory or access_dir()
    if not serving(port, directory):
        raise FileNotFoundError(f"arbora is not serving on port {port}")
    codes = _codes(directory, port)
    unused = sorted(codes.iterdir(), key=lambda item: item.stat().st_mtime_ns)
    for old in unused[: max(0, len(unused) - _MAX_CODES + 1)]:
        old.unlink(missing_ok=True)
    code = secrets.token_urlsafe(24)
    _write_private(codes / _digest(code), "")
    return code


def code_unused(port: int, code: str) -> bool:
    """Whether the code still waits for the page that exchanges it."""
    return (access_dir() / f"codes-{port}" / _digest(code)).is_file()


def _served_secret(directory: Path, port: int) -> str:
    """The secret of ``port`` while arbora serves it and only its user can read it."""
    if not serving(port, directory):
        return ""
    try:
        return stored_secret(directory / f"secret-{port}")
    except OSError:
        return ""


def secret_for(url: str, directory: Path | None = None) -> str:
    """The local secret for arbora's own clients, or ``""``.

    Only for a literal loopback address, only the file of exactly its port, and only
    while arbora serves it: the secret is never sent to anything else.
    """
    try:
        parsed = urlsplit(url)
        local = ipaddress.ip_address(parsed.hostname or "").is_loopback
        port = parsed.port
    except ValueError:
        return ""
    if not local or port is None:
        return ""
    return _served_secret(directory or access_dir(), port)


def bearer_for(url: str, given: str) -> str:
    """The token a client of ``url`` sends: the given one, else the local secret."""
    return given or secret_for(url)


class LocalAccess:
    """The secret, codes and page sessions of one serving process."""

    def __init__(self, port: int, directory: Path | None = None) -> None:
        self._directory = directory or access_dir()
        self._ports = [port]
        self._secret = ""
        self._pages: dict[str, _PageSession] = {}
        self._page: ServedPage | None = None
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

    def serves(self, port: int) -> bool:
        return port in self._ports

    @property
    def page(self) -> ServedPage | None:
        """The page on which the person decides, once it takes requests."""
        return self._page

    def note_page(self, port: int, *, full: bool) -> None:
        """Write down where the page is, so that ``arbora open`` finds it."""
        self.forget_page()
        self._sweep()
        self._page = page = ServedPage(port, tuple(self._ports), full)
        said = {"port": port, "ports": page.ports, "full": full}
        _write_private(self._directory / f"page-{port}", json.dumps(said))

    def forget_page(self) -> None:
        """The page takes no requests any more."""
        if self._page is not None:
            (self._directory / f"page-{self._page.port}").unlink(missing_ok=True)
        self._page = None

    def _sweep(self) -> None:
        """Remove what a killed process left of a page that had a port for one run."""
        for left in self._directory.glob("page-*"):
            page = _read_page(left)
            if page and not page.full and not serving(page.port, self._directory):
                _remove_port(self._directory, page.port)

    def _claim(self, port: int) -> None:
        """Take ``port``, unless another process serves it, and keep its secret.

        Codes left from an earlier start are dropped. A second port of this process
        gets the secret of the first.
        """
        lock = FileLock(self._directory / f"lock-{port}")
        try:
            # A moment's wait: a probe of ``serving`` holds the lock very briefly.
            lock.acquire(timeout=1)
        except Timeout:
            raise PermissionError(
                f"Another arbora already serves port {port}"
            ) from None
        self._locks.append(lock)
        (self._directory / f"page-{port}").unlink(missing_ok=True)
        for old in _codes(self._directory, port).iterdir():
            old.unlink(missing_ok=True)
        self._keep_secret(self._directory / f"secret-{port}")

    def _keep_secret(self, path: Path) -> None:
        """Read the installation's secret, or write one where there is none."""
        kept = stored_secret(path)
        if not self._secret:
            self._secret = kept or secrets.token_urlsafe(32)
        if kept != self._secret:
            _write_private(path, self._secret)

    def close(self) -> None:
        """Stop serving: release the ports; the secret stays for the next start."""
        page = self._page
        self.forget_page()
        for lock in self._locks:
            lock.release()
        self._locks.clear()
        _remove_page(self._directory, page)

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
        now = time.monotonic()
        self._pages[value] = _PageSession(now, now)
        while len(self._pages) > _MAX_PAGES:
            del self._pages[next(iter(self._pages))]
        return value

    def admit(self, headers: Mapping[str, str], *, repeated: str = "") -> str:
        """``"secret"`` or ``"page"`` for a request that proves itself.

        ``repeated`` names a request that a page may also send by a timer. The same one
        again does not count as use of the page session.
        """
        presented = headers.get("authorization", "")
        if presented and secrets.compare_digest(
            presented.encode(), f"Bearer {self._secret}".encode()
        ):
            return "secret"
        page = headers.get(PAGE_HEADER, "")
        if not presented and self._knows(page, repeated):
            return "page"
        raise LocalSecretRequired("The local secret is required")

    def _knows(self, page: str, repeated: str) -> bool:
        """Whether this is a page session that has not ended."""
        now = time.monotonic()
        for known, session in list(self._pages.items()):
            if session.ended(now):
                del self._pages[known]
        for known, session in self._pages.items():
            if secrets.compare_digest(page.encode(), known.encode()):
                session.note(now, repeated)
                return True
        return False
