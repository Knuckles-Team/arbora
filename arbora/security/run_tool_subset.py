"""The tool subset of the run a call executes inside (ARBORA-A2A-R002.2).

The routing decision's selected tools ride the native run scope to the harness
(``ARBORA-A2A-R002.2.1``). This is the one place the invoke pipeline reads the same
subset from, so the door refuses a call outside it whatever the harness checks.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_SUBSET: ContextVar[tuple[str, ...]] = ContextVar("arbora_run_tool_subset", default=())
_INSIDE_RUN: ContextVar[bool] = ContextVar("arbora_inside_agent_run", default=False)


def run_tool_subset() -> tuple[str, ...]:
    """The subset of the run this call executes inside; empty means unrestricted."""
    return _SUBSET.get()


def inside_agent_run() -> bool:
    """Whether this call is made by an agent's run, whoever the run's identity is."""
    return _INSIDE_RUN.get()


@contextmanager
def bind_run_tool_subset(subset: tuple[str, ...]) -> Iterator[None]:
    """Make ``subset`` the one the door enforces for calls made inside the block."""
    token = _SUBSET.set(tuple(subset))
    inside = _INSIDE_RUN.set(True)
    try:
        yield
    finally:
        _INSIDE_RUN.reset(inside)
        _SUBSET.reset(token)
