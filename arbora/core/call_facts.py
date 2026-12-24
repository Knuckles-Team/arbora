"""Facts that the parts of one invocation share (ARBORA-FLEET-R101.41).

One invocation asks several times whether a call is allowed. The first answer counts for
all of them; the next invocation asks again.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

__all__ = ["call_facts", "shared_fact"]

_facts: ContextVar[dict[Any, Any] | None] = ContextVar(
    "arbora_call_facts", default=None
)


@contextmanager
def call_facts() -> Iterator[None]:
    """The facts of one invocation; an inner invocation has its own."""
    token = _facts.set({})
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
