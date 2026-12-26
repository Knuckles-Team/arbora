"""Facts that the parts of one invocation share (ARBORA-FLEET-R101.41).

One invocation asks several times whether a call is allowed. The first answer counts for
all of them; the next invocation asks again.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

__all__ = [
    "asked_once",
    "call_facts",
    "running_operation",
    "shared_fact",
    "waited_for",
    "waiting_for",
]

_facts: ContextVar[dict[Any, Any] | None] = ContextVar(
    "arbora_call_facts", default=None
)


#: The fact that names the operation of the invocation.
_RUNS = "runs"


def running_operation() -> str:
    """The id of the operation that runs in this context, or that there is none."""
    return str((_facts.get() or {}).get(_RUNS, "a call outside of an operation"))


@contextmanager
def call_facts(operation: str = "a call without a name") -> Iterator[None]:
    """The facts of one invocation; an inner invocation has its own."""
    token = _facts.set({_RUNS: operation})
    try:
        yield
    finally:
        _facts.reset(token)


async def shared_fact(key: Any, read: Callable[[], Awaitable[Any]]) -> Any:
    """The fact that this invocation has read already, else what ``read`` answers now."""
    facts = _facts.get()
    if facts is None:
        return await read()
    if key not in facts:
        facts[key] = await read()
    return facts[key]


#: The fact that names what the invocation waits for.
_WAITS = "waits for"


@contextmanager
def waiting_for(what: str) -> Iterator[None]:
    """Note what this invocation waits for; the note stays when its time runs out there."""
    facts = _facts.get()
    if facts is None:
        yield
        return
    facts[_WAITS] = what
    yield
    facts.pop(_WAITS, None)


def waited_for() -> str:
    """What the invocation waited for when its time ran out; empty when nothing is noted."""
    return str((_facts.get() or {}).get(_WAITS, ""))


def asked_once[Fact](
    read: Callable[[], Awaitable[Fact]],
) -> Callable[[], Awaitable[Fact]]:
    """``read``, whose first answer serves each later question of the same check."""
    told: list[Fact] = []

    async def answer() -> Fact:
        if not told:
            told.append(await read())
        return told[0]

    return answer
