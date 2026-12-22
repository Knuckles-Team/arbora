"""Whether only the operator can write the fleet file (ARBORA-FLEET-R101.33).

Whoever writes ``mcp_config.json`` decides which commands arbora starts, so a command in
it needs no further approval while the file belongs to root or to the account that runs
arbora and nobody else can write it. Arbora itself writes no entry into this file.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

__all__ = ["read_operator_file"]


def read_operator_file(path: Path) -> tuple[bytes, bool]:
    """The content, and whether only root or the operator could have written it.

    The rights are those of the file that was opened, not of whatever has its name later.
    """
    with path.open("rb") as stream:
        return stream.read(), _only_the_operator_writes(os.fstat(stream.fileno()))


def _only_the_operator_writes(found: os.stat_result) -> bool:
    own_account = getattr(os, "geteuid", None)
    if own_account is None:  # no owner and mode to read on this system
        return False
    if found.st_uid not in (0, own_account()) or found.st_mode & stat.S_IWOTH:
        return False
    return not found.st_mode & stat.S_IWGRP or _own_group(found)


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
