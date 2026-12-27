"""Who can write the fleet file (ARBORA-FLEET-R101.33).

Whoever writes ``mcp_config.json`` decides which commands arbora starts. The file is the
operator's while it and its folder belong to root, or while it is on a read-only mount:
arbora itself can not write it then. A file of the account that runs arbora is a weaker
word, because an agent under the same account can write it. It counts where one person
uses arbora, and there each new entry waits for this person.
"""

from __future__ import annotations

import enum
import os
import stat
from pathlib import Path

__all__ = ["Writer", "read_operator_file", "written_by"]


class Writer(enum.StrEnum):
    """Who beside root can write the fleet file; false when that is anybody else."""

    OTHERS = ""
    OWN_ACCOUNT = "own_account"
    OPERATOR = "operator"


def read_operator_file(path: Path) -> tuple[bytes, Writer]:
    """The content, and who could have written it.

    The rights are those of the file that was opened, not of whatever has its name later.
    The folder counts too, because its writer can put another file in this place.
    """
    with path.open("rb") as stream:
        return stream.read(), _writer(path, stream.fileno())


def written_by(path: Path) -> Writer:
    """Who could have written the file."""
    with path.open("rb") as stream:
        return _writer(path, stream.fileno())


def _writer(path: Path, descriptor: int) -> Writer:
    found = os.fstat(descriptor)
    if _on_a_read_only_mount(descriptor):
        # The deployment put it there. Its owner and group are accounts of the host, which
        # have no known name here, so any write right beside the owner's counts.
        writable = bool(found.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
        return Writer.OTHERS if writable else Writer.OPERATOR
    writers = {_writer_of(found), _writer_of(path.resolve().parent.stat())}
    weakest = (Writer.OTHERS, Writer.OWN_ACCOUNT, Writer.OPERATOR)
    return next(writer for writer in weakest if writer in writers)


def _on_a_read_only_mount(descriptor: int) -> bool:
    read = getattr(os, "fstatvfs", None)
    return read is not None and bool(read(descriptor).f_flag & os.ST_RDONLY)


def _writer_of(found: os.stat_result) -> Writer:
    own_account = getattr(os, "geteuid", None)
    if own_account is None:  # no owner and mode to read on this system
        return Writer.OTHERS
    if found.st_uid not in (0, own_account()) or _open_to_others(found):
        return Writer.OTHERS
    # An arbora that runs as root can write everything, and one with the group of root
    # what that group can write.
    by_root = found.st_uid == 0 != own_account() and not found.st_mode & stat.S_IWGRP
    return Writer.OPERATOR if by_root else Writer.OWN_ACCOUNT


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
