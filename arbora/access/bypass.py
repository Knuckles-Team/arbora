"""What the host allows of the mode in which arbora approves for a person (ARBORA-OPS-R918.29).

It is one file in a folder that only root of the host can write, and arbora sees that folder
read-only. The file names the tenant, the people of the directory who may switch the mode
on, the clients through which they work, how long one switching on is good for, and when the
permission begins and ends. It switches nothing on: that is the part of the person
(:mod:`arbora.access.bypass_switch`). Anything else than one sound file of root means that
the mode is off for everybody, so deleting the file always ends it.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "BYPASS_FILE",
    "BYPASS_FOLDER",
    "DAY_MS",
    "DEFAULT_MS",
    "MAX_MS",
    "Allowance",
    "read_bypass",
    "remove_bypass",
    "write_bypass",
]

BYPASS_FILE = "bypass.json"
#: Fixed, so that no setting can name another folder. Arbora sees it read-only.
BYPASS_FOLDER = Path("/etc/arbora/bypass")
DAY_MS = 24 * 3_600_000
DEFAULT_MS = DAY_MS // 3
#: The longest time one switching on is good for.
MAX_MS = 30 * DAY_MS
_MAX_BYTES = 16_384
_ROOT = 0
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True, slots=True)
class Allowance:
    """Who may let arbora approve in their place, and for how long at most."""

    tenant: str
    #: Their ids in the engine's directory.
    people: tuple[str, ...]
    #: The clients through which they work; a request of another one waits.
    clients: tuple[str, ...]
    #: The longest time that one switching on is good for.
    longest_ms: int
    since_ms: int
    until_ms: int


def _names(row: Mapping[str, Any]) -> bool:
    """Whether the tenant, at least one person and at least one client are plain names."""
    named = _plain(row["tenant"]) and _listed(row["people"])
    return named and _listed(row["clients"])


def _plain(name: Any) -> bool:
    return isinstance(name, str) and bool(name.strip())


def _listed(names: Any) -> bool:
    return isinstance(names, list) and bool(names) and all(map(_plain, names))


def _times(row: Mapping[str, Any]) -> bool:
    """Whether the permission and each switching on end, within the longest time."""
    since, until, longest = row["since_ms"], row["until_ms"], row["longest_ms"]
    whole = [type(since), type(until), type(longest)] == [int] * 3
    return whole and _in_time(until - since) and _in_time(longest)


def _in_time(span: int) -> bool:
    return 0 < span <= MAX_MS


def _parsed(text: bytes) -> Allowance:
    """The content of one file; whatever is not exactly the form raises."""
    row = json.loads(text)
    if set(row) != set(Allowance.__slots__) or not (_names(row) and _times(row)):
        raise ValueError("not a bypass file")
    lists = {"people": tuple(row["people"]), "clients": tuple(row["clients"])}
    return Allowance(**{**row, **lists})


def _roots_alone(found: os.stat_result, kind: int, owner: int) -> bool:
    """Whether ``found`` belongs to root and nobody else may write it."""
    writable = stat.S_IMODE(found.st_mode) & (stat.S_IWGRP | stat.S_IWOTH)
    return stat.S_IFMT(found.st_mode) == kind and found.st_uid == owner and not writable


@contextmanager
def _opened(path: str | Path, flags: int, at: int | None = None) -> Iterator[int]:
    handle = os.open(path, flags, dir_fd=at)
    try:
        yield handle
    finally:
        os.close(handle)


def _content(folder: Path, owner: int, by_the_host: bool) -> bytes:
    """The file as root left it, or ``PermissionError`` when another could have written it."""
    reading = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with _opened(folder, _FOLDER) as at, _opened(BYPASS_FILE, reading, at) as handle:
        sound = _roots_alone(os.fstat(at), stat.S_IFDIR, owner) and _roots_alone(
            os.fstat(handle), stat.S_IFREG, owner
        )
        if not sound:
            raise PermissionError("the bypass file is not root's alone")
        own = (os.access(name, os.W_OK, dir_fd=at) for name in (".", BYPASS_FILE))
        if not by_the_host and any(own):
            raise PermissionError("arbora could write the bypass file itself")
        return os.read(handle, _MAX_BYTES)


def read_bypass(
    folder: Path, now_ms: int, *, owner: int = _ROOT, by_the_host: bool = False
) -> Allowance | None:
    """What the host allows now; ``None`` means nothing, for whatever reason.

    A process that could write the file itself reads it as off. ``by_the_host`` is for the
    host command, which root runs.
    """
    try:
        found = _parsed(_content(folder, owner, by_the_host))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return found if found.since_ms <= now_ms < found.until_ms else None


def write_bypass(folder: Path, bypass: Allowance) -> None:
    """Write the file as root, whole or not at all."""
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(asdict(bypass), indent=2).encode()
    fresh = f".{BYPASS_FILE}.new"
    creating = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    with _opened(folder, _FOLDER) as at:
        os.fchmod(at, 0o755)
        _removed(fresh, at)
        handle = os.open(fresh, creating, 0o644, dir_fd=at)
        with os.fdopen(handle, "wb") as file:
            os.fchmod(handle, 0o644)
            file.write(text)
            file.flush()
            os.fsync(handle)
        os.replace(fresh, BYPASS_FILE, src_dir_fd=at, dst_dir_fd=at)
        os.fsync(at)


def _removed(name: str, at: int) -> bool:
    try:
        os.unlink(name, dir_fd=at)
    except FileNotFoundError:
        return False
    return True


def remove_bypass(folder: Path) -> bool:
    """End the permission; false when there was no file."""
    try:
        with _opened(folder, _FOLDER) as at:
            return _removed(BYPASS_FILE, at)
    except FileNotFoundError:
        return False
