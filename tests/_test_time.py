"""How long the present test may still wait, so that a wait ends it and never a kill.

The limit of a test ends the whole process: what did not come stays unknown, and every
other result is lost. So each named wait of a boot ends a little before that limit.
"""

from __future__ import annotations

import time

import pytest

#: What is left for the message, the logs and the end of the started processes.
LAST_WORDS_S = 20.0

_ENDS_AT = pytest.StashKey[float]()
_running: list[pytest.Item] = []


def limit_of(item: pytest.Item) -> float:
    """The limit of a test in seconds; the last mark of its module or the suite's."""
    mark = item.get_closest_marker("timeout")
    if mark is not None:
        return float(mark.args[0] if mark.args else mark.kwargs["timeout"])
    return float(item.config.getini("timeout") or 0)


def begins(item: pytest.Item) -> None:
    limit = limit_of(item)
    item.stash[_ENDS_AT] = time.monotonic() + (limit or float("inf"))
    _running[:] = [item]


def within(seconds: float) -> float:
    """``seconds``, or less when the limit of the test comes first."""
    if not _running:
        return seconds
    left = _running[0].stash[_ENDS_AT] - time.monotonic() - LAST_WORDS_S
    return max(1.0, min(seconds, left))
