"""Whether only the operator can write the fleet file (ARBORA-FLEET-R101.33).

Whoever writes ``mcp_config.json`` decides which commands arbora starts, so a command in
it needs no further approval while the file and its folder belong to root or to the
account that runs arbora and nobody else can write them. No served operation of arbora
writes this file.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

__all__ = ["read_operator_file", "written_by_operator"]


def read_operator_file(path: Path) -> tuple[bytes, bool]:
    """The content, and whether only root or the operator could have written it.

    The rights are those of the file that was opened, not of whatever has its name later.
    The folder counts too, because its writer can put another file in this place.
    """
    with path.open("rb") as stream:
        return stream.read(), _written_by_operator(path, stream.fileno())


def written_by_operator(path: Path) -> bool:
    """Whether only root or the operator could have written the file."""
    with path.open("rb") as stream:
        return _written_by_operator(path, stream.fileno())


def _written_by_operator(path: Path, descriptor: int) -> bool:
    found = os.fstat(descriptor)
    if _on_a_read_only_mount(descriptor):
        # The deployment put it there. Its owner and group are accounts of the host, which
        # have no known name here, so any write right beside the owner's counts.
        return not found.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    folder = path.resolve().parent.stat()
    return all(map(_only_the_operator_writes, (found, folder)))


def _on_a_read_only_mount(descriptor: int) -> bool:
    read = getattr(os, "fstatvfs", None)
    return read is not None and bool(read(descriptor).f_flag & os.ST_RDONLY)


def _only_the_operator_writes(found: os.stat_result) -> bool:
    own_account = getattr(os, "geteuid", None)
    if own_account is None:  # no owner and mode to read on this system
        return False
    return found.st_uid in (0, own_account()) and not _open_to_others(found)


def _open_to_others(found: os.stat_result) -> bool:
    """Whether somebody beside the owner has the write right."""
    if found.st_mode & stat.S_IWOTH:
        return True
    return bool(found.st_mode & stat.S_IWGRP) and not _own_group(found)


def _own_group(found: os.stat_result) -> bool:
    """Whether the group is the owner's private one, as many systems give each user."""
    import grp
    import pwd

    try:
        owner = pwd.getpwuid(found.st_uid).pw_name
        group = grp.getgrgid(found.st_gid)
    except KeyError:
        return False
    return group.gr_name == owner and set(group.gr_mem) <= {owner}
