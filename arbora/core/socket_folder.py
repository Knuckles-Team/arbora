"""A private folder for a socket, whose path the system accepts.

A socket's path may have about 100 characters, however long the temporary folder of the
installation is, for example below a long home folder.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

__all__ = ["socket_folder"]

#: The shortest limit of the supported systems, without the closing zero byte.
_MAX_PATH_BYTES = 103


def socket_folder(prefix: str, socket_name: str) -> Path:
    """A new folder that only this user can open; the caller removes it.

    It lies in the temporary folder of the installation, or in ``/tmp`` when the path of
    ``socket_name`` would be too long there.
    """
    folder = Path(tempfile.mkdtemp(prefix=prefix))
    if len(os.fsencode(folder / socket_name)) <= _MAX_PATH_BYTES:
        return folder
    folder.rmdir()
    return Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))  # nosec B108 -- 0700, new name
