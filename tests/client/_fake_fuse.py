"""An injected binding double of the FUSE mount tests (R008.6).

No real kernel mount runs in the repository suite: the binding builds against
the libfuse 3 headers and runs where ``/dev/fuse`` exists, so the adapter
tests inject this module-shaped double instead of the binding itself
(``research.md`` records why). It keeps the binding's contract — ``FUSEError``,
``EntryAttributes``, ``FileInfo``, ``FileHandleT``, ``StatvfsData``,
``Operations``, ``ROOT_INODE``, ``readdir_reply``, ``init``/``main``/``close``
— records what the adapter mounted and what a scripted session observed, and
answers the mount options the adapter declared.
"""

from __future__ import annotations

import errno
from typing import Any


class FUSEError(Exception):
    """The binding's refusal type: carries the errno the kernel sees."""

    def __init__(self, code: int) -> None:
        self.code = code
        super().__init__(f"FUSEError({code})")


class EntryAttributes:
    """The binding's attribute record double."""

    def __init__(self) -> None:
        self.st_ino = 0
        self.st_mode = 0
        self.st_size = 0
        self.st_nlink = 1
        self.entry_timeout = 0.0
        self.attr_timeout = 0.0
        self.st_uid = 0
        self.st_gid = 0
        self.st_atime_ns = 0
        self.st_mtime_ns = 0
        self.st_ctime_ns = 0


class FileInfo:
    """The binding's open-result double."""

    def __init__(
        self, fh: int = 0, direct_io: int = 0, keep_cache: int = 1, nonseekable: int = 0
    ) -> None:
        self.fh = fh
        self.direct_io = direct_io
        self.keep_cache = keep_cache
        self.nonseekable = nonseekable


class StatvfsData:
    """The binding's statvfs double."""

    def __init__(self) -> None:
        self.f_bsize = 0
        self.f_frsize = 0
        self.f_blocks = 0
        self.f_bfree = 0
        self.f_bavail = 0
        self.f_files = 0
        self.f_ffree = 0
        self.f_favail = 0
        self.f_namemax = 0


#: The binding's file-handle and root-inode types.
FileHandleT = int
ROOT_INODE = 1

#: The attribute-record type under an alias the double's class body does not
#: shadow: the class body rebinds ``EntryAttributes`` as an attribute, so
#: annotations inside it name the alias instead.
AttrRecord = EntryAttributes


class Operations:
    """The binding's operations base: unimplemented handlers refuse ENOSYS."""

    supports_dot_lookup = True
    enable_writeback_cache = False
    enable_acl = False

    def init(self) -> None:
        """The binding calls this just before serving."""

    async def getattr(self, inode: int, ctx: Any) -> Any:
        raise FUSEError(errno.ENOSYS)

    async def statfs(self, ctx: Any) -> Any:
        raise FUSEError(errno.ENOSYS)


def readdir_reply(
    token: list[tuple[bytes, EntryAttributes, int]],
    name: bytes,
    attr: EntryAttributes,
    next_id: int,
) -> bool:
    """One directory reply of the scripted session: recorded on the token."""
    token.append((name, attr, next_id))
    return True


class FakeBinding:
    """The module-shaped binding double: records mounts and runs a session.

    ``session`` is an async callable the test scripts; ``main`` runs it over
    the adapter's operations once the adapter mounted. Every mount records
    its operations, mountpoint and options; ``close`` records the close.
    """

    FUSEError = FUSEError
    EntryAttributes = EntryAttributes
    FileInfo = FileInfo
    FileHandleT = FileHandleT
    StatvfsData = StatvfsData
    Operations = Operations
    ROOT_INODE = ROOT_INODE
    default_options = frozenset({"default_permissions"})

    def __init__(self, session: Any = None) -> None:
        self.session = session
        self.mounts: list[tuple[Any, str, set[str]]] = []
        self.observations: dict[str, Any] = {}
        self.closed = False
        self.ops: Any = None

    @staticmethod
    def readdir_reply(
        token: list[tuple[bytes, AttrRecord, int]],
        name: bytes,
        attr: AttrRecord,
        next_id: int,
    ) -> bool:
        """One directory reply: recorded on the token the session reads."""
        return readdir_reply(token, name, attr, next_id)

    def init(self, ops: Any, mountpoint: str, options: set[str]) -> None:
        self.ops = ops
        self.mounts.append((ops, mountpoint, set(options)))

    async def main(self) -> None:
        if self.session is not None:
            await self.session(self, self.ops)

    def close(self) -> None:
        self.closed = True
