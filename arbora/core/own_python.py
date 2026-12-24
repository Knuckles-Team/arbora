"""How this process starts another Python (ARBORA-HOST-R050).

``python -m`` and ``python -c`` look for modules in the current folder first. arbora is
often started inside a project that somebody else wrote, and a file there that is named
like a library would run with the rights of the person. Every Python that arbora starts is
started through :func:`python_command`, which takes the current folder off that path.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

__all__ = ["installed_only", "python_command"]


def python_command(*arguments: str, python: str | None = None) -> list[str]:
    """The command that runs Python with ``arguments`` and without the current folder."""
    return [python or sys.executable, "-P", *arguments]


def installed_only(environment: Mapping[str, str]) -> dict[str, str]:
    """``environment`` with a ``PYTHONPATH`` of full paths only.

    Another entry, also an empty one, means the folder of whoever starts the child.
    """
    paths = environment.get("PYTHONPATH", "").split(os.pathsep)
    kept = os.pathsep.join(path for path in paths if os.path.isabs(path))
    given = {k: v for k, v in environment.items() if k != "PYTHONPATH"}
    return {**given, "PYTHONPATH": kept} if kept else given
