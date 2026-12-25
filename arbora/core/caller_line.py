"""How long the line of a caller stays open while an agent run works (ARBORA-A2A-R001.8).

A client closes its line after a while and then does not know what became of its run. The
doors of arbora therefore name the moment at which they want to have answered. Arbora's own
callers use no line, and neither does an agent run: they wait for as long as the run takes.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

__all__ = [
    "DEFAULT_ANSWER_SECONDS",
    "RUN_OPERATION",
    "line_seconds_left",
    "no_line",
    "on_a_line",
]

#: Below the limit of 30 seconds that common clients have for an answer.
DEFAULT_ANSWER_SECONDS = 25.0

#: The operation whose answer is an agent run, and the one that a door may cut short.
RUN_OPERATION = "agents.run"
#: The value while arbora itself waits. No door inside changes it.
_INSIDE = math.inf
_since: ContextVar[float | None] = ContextVar("arbora_caller_line", default=None)


@contextmanager
def _bound(since: float) -> Iterator[None]:
    token = _since.set(since)
    try:
        yield
    finally:
        _since.reset(token)


@contextmanager
def on_a_line(op_id: str) -> Iterator[None]:
    """A caller outside of arbora waits for ``op_id`` from now on.

    A run that another operation starts, such as a step of a plan, answers that
    operation and not the line.
    """
    inside = _since.get() == _INSIDE or op_id != RUN_OPERATION
    with _bound(_INSIDE if inside else time.monotonic()):
        yield


@contextmanager
def no_line() -> Iterator[None]:
    """What runs here answers nobody's line."""
    with _bound(_INSIDE):
        yield


def line_seconds_left(answer_seconds: float) -> float | None:
    """The time to the answer that the line needs; ``None`` when no line waits."""
    since = _since.get()
    if since is None or since == _INSIDE:
        return None
    return max(0.0, since + answer_seconds - time.monotonic())
