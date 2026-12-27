"""The tool subset of the run a call executes inside (ARBORA-A2A-R002.2).

The routing decision's selected tools ride the native run scope to the harness
(``ARBORA-A2A-R002.2.1``). This is the one place the invoke pipeline reads the same
subset from, so the door refuses a call outside it whatever the harness checks.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_SUBSET: ContextVar[tuple[str, ...]] = ContextVar("arbora_run_tool_subset", default=())
_INSIDE_RUN: ContextVar[bool] = ContextVar("arbora_inside_agent_run", default=False)
#: The WorkItem of the durable run this call is made in; empty outside of one.
_ITEM: ContextVar[str] = ContextVar("arbora_asking_run_item", default="")
#: Which agent of which step makes this call, as the text that the approver reads.
_AGENT: ContextVar[str] = ContextVar("arbora_asking_agent", default="")


#: What a person reads before such a call starts, in the session and on the page.
AFTER_SECRETS = (
    "After a file with secrets: this agent, program or operation may send on what was read, "
    "without asking again."
)


def asking_agent() -> str:
    """The agent, its step and the run above it, as JSON; empty outside of a run."""
    return _AGENT.get()


def asking_run_item() -> str:
    """The WorkItem of the run that makes this call; empty for a call outside of one."""
    return _ITEM.get()


def run_tool_subset() -> tuple[str, ...]:
    """The subset of the run this call executes inside; empty means unrestricted."""
    return _SUBSET.get()


def inside_agent_run() -> bool:
    """Whether this call is made by an agent's run, whoever the run's identity is."""
    return _INSIDE_RUN.get()


@contextmanager
def asking_after_secrets(starts: bool) -> Iterator[None]:
    """Let an approver read :data:`AFTER_SECRETS` when the call ``starts`` such work."""
    said = {**json.loads(_AGENT.get() or "{}"), "after_secrets": True}
    token = _AGENT.set(json.dumps(said) if starts else _AGENT.get())
    try:
        yield
    finally:
        _AGENT.reset(token)


def _item_inside(item: str) -> str:
    return item or _ITEM.get()


def _agent_inside(agent: str) -> str:
    return agent or _AGENT.get()


@contextmanager
def bind_run_tool_subset(
    subset: tuple[str, ...], item: str = "", agent: str = ""
) -> Iterator[None]:
    """Make ``subset`` the one the door enforces for calls made inside the block.

    ``item`` names the WorkItem of the run and ``agent`` who works in it; a block without
    them stays in the run around it.
    """
    token = _SUBSET.set(tuple(subset))
    inside = _INSIDE_RUN.set(True)
    held = _ITEM.set(_item_inside(item))
    asking = _AGENT.set(_agent_inside(agent))
    try:
        yield
    finally:
        _AGENT.reset(asking)
        _ITEM.reset(held)
        _INSIDE_RUN.reset(inside)
        _SUBSET.reset(token)
