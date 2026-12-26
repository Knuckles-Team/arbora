"""Which tool of a run is under way here, so that others can tell when it only waits.

The harness opens :func:`tool_scope` around each tool. A run that the tool starts takes
:func:`current_tool_work` as its outer work, and :func:`only_waits` marks a pause: in both
cases the time of the run around it stands still (ARBORA-A2A-R038.3).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from meristem.graph.run_clock import ToolWork

__all__ = [
    "ToolTime",
    "current_tool_work",
    "only_waits",
    "timed_tool",
    "tool_scope",
    "waited_time",
]

#: Parallel tools run in contexts of their own, so none sees the work of another.
_TOOL_WORK: ContextVar[ToolWork | None] = ContextVar("arbora_tool_work", default=None)


@dataclass(slots=True)
class ToolTime:
    """How long one tool worked, without the time in which it only waited."""

    begun: float
    waited: float = 0.0
    worked: float = 0.0


_TOOL_TIME: ContextVar[ToolTime | None] = ContextVar("arbora_tool_time", default=None)


@contextmanager
def timed_tool() -> Iterator[ToolTime]:
    """Measure the tool of this block; ``worked`` is known at its end."""
    time_of = ToolTime(time.monotonic())
    token = _TOOL_TIME.set(time_of)
    try:
        yield time_of
    finally:
        _TOOL_TIME.reset(token)
        taken = time.monotonic() - time_of.begun
        # Waits beside each other can be longer together than the tool itself.
        time_of.worked = max(0.0, taken - time_of.waited)


@contextmanager
def waited_time() -> Iterator[None]:
    """The tool only waits in this block: for a person, a place or a run of its own."""
    time_of, begun = _TOOL_TIME.get(), time.monotonic()
    try:
        yield
    finally:
        if time_of is not None:
            time_of.waited += time.monotonic() - begun


@contextmanager
def tool_scope(work: ToolWork | None) -> Iterator[None]:
    """The host's block around one tool of a run; ``None`` for work of its own."""
    token = _TOOL_WORK.set(work)
    try:
        yield
    finally:
        _TOOL_WORK.reset(token)


def current_tool_work() -> ToolWork | None:
    """The tool that is under way in this context, or ``None`` outside of one."""
    return _TOOL_WORK.get()


def _wait_of(for_a_person: bool) -> Any:
    from meristem.graph.run_clock import Wait

    return Wait.PERSON if for_a_person else Wait.PLACE


@asynccontextmanager
async def only_waits(*, for_a_person: bool = False) -> AsyncIterator[None]:
    """The tool does nothing in this block, so the time of its run stands still.

    A wait ``for_a_person`` has an end of its own, the one of the question. The limit for
    a place at the model does not end it.
    """
    from meristem.graph.run_clock import RunClock

    clock = RunClock(outer=current_tool_work())
    async with clock.limited(asyncio.timeout(None)):
        with clock.waiting(_wait_of(for_a_person)), waited_time():
            yield
