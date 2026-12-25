"""A private folder for a socket, whose path the system accepts.

A socket's path may have about 100 characters, however long the temporary folder of the
installation is, for example below a long home folder.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from arbora.core.environment import read_env

__all__ = ["SocketFolderTooLong", "socket_folder"]

#: The shortest limit of the supported systems, without the closing zero byte.
_MAX_PATH_BYTES = 103


class SocketFolderTooLong(RuntimeError):
    """No folder of this installation is short enough for a socket."""

    def __init__(self, folder: str) -> None:
        super().__init__(
            f"a socket can not lie in {folder}, because its path would have more than "
            f"{_MAX_PATH_BYTES} characters; set TMPDIR to a folder with a shorter path"
        )


def socket_folder(prefix: str, socket_name: str) -> Path:
    """A new folder that only this user can open; the caller removes it.

    It lies in the temporary folder of the installation. Where the path of ``socket_name``
    would be too long, it lies in the user's own runtime folder (``XDG_RUNTIME_DIR``).

    Raises:
        SocketFolderTooLong: neither folder is short enough.
    """
    # The random part of the name has eight characters.
    base = _short_base(Path(f"{prefix}{'x' * 8}") / socket_name)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base))


def _short_base(longest: Path) -> str:
    """The first folder that is short enough for a socket at ``longest`` in it."""
    usual = tempfile.gettempdir()
    for base in (usual, read_env("XDG_RUNTIME_DIR") or usual):
        if _holds(base, longest):
            return base
    raise SocketFolderTooLong(usual)


def _holds(base: str, place: Path) -> bool:
    """Whether ``base`` is there and short enough for a socket at ``place`` in it."""
    return Path(base).is_dir() and len(os.fsencode(base / place)) <= _MAX_PATH_BYTES
