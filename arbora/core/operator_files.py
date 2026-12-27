"""The files that decide what arbora starts, which no tool of an agent may change.

The fleet file names commands and addresses, and an agent of a person who uses arbora alone
runs under the account that can write it. The answer follows links on this machine. A folder of
a client may lie on another one, so there only the written path counts (ARBORA-ACP-R001.11). A
command can still hide a path in a script or a variable; an entry that comes in that way is
not served before the person confirms it (ARBORA-FLEET-R101.33).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from arbora.core.settings import config_dir, mcp_config_path

__all__ = ["is_operator_file", "names_operator_file"]

_WORDS = re.compile(r"[^\s'\"`;|&()<>=,]+")


def _as_written(path: str | Path) -> Path:
    return Path(os.path.normpath(path))


def is_operator_file(path: str | Path, *, links: bool = True) -> bool:
    """Whether the path is the fleet file, arbora's configuration folder or inside it.

    Without ``links`` the disk of this machine is not looked at.
    """
    real = Path.resolve if links else _as_written
    try:
        target = real(Path(path))
        folder, file = real(config_dir()), real(mcp_config_path())
    except (OSError, RuntimeError, ValueError):  # it can not be judged
        return True
    return target == file or target.is_relative_to(folder)


def names_operator_file(line: str, cwd: str, *, links: bool = True) -> bool:
    """Whether a command runs in the configuration folder or visibly names such a file."""
    if is_operator_file(cwd, links=links):
        return True
    words = (
        os.path.expanduser(os.path.expandvars(word)) for word in _WORDS.findall(line)
    )
    return any(is_operator_file(Path(cwd, word), links=links) for word in words)
