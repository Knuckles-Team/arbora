"""Whether a running operation has sent anything that can change something.

An operation that fails before that has a certain end: nothing was done. Only one that sent
a change, and got no answer that arbora understood, has an unknown end. The clients that
send say so here; the invoke path opens one watch for each dispatch and reads it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache

__all__ = [
    "EngineRequestInvalid",
    "change_left",
    "changes_data",
    "mark_change_left",
    "watching",
]


@dataclass(slots=True)
class _Watch:
    """Set once a change was sent, and never cleared. Threads and tasks share it."""

    left: bool = False


_watch: ContextVar[_Watch | None] = ContextVar("arbora_effect_watch", default=None)


@contextmanager
def watching() -> Iterator[None]:
    """Watch one dispatch; what it sent counts for the operation around it too."""
    outer, own = _watch.get(), _Watch()
    token = _watch.set(own)
    try:
        yield
    finally:
        _watch.reset(token)
        if outer is not None and own.left:
            outer.left = True


def mark_change_left() -> None:
    """Say, right before it is sent, that a request which can change something leaves."""
    found = _watch.get()
    if found is not None:
        found.left = True


def change_left() -> bool:
    """Whether a change left; without a watch nobody knows, so it counts as sent."""
    found = _watch.get()
    return found is None or found.left


@lru_cache(maxsize=1)
def _reads() -> frozenset[str]:
    from medulla import engine

    rows = json.loads(engine.method_catalog())["methods"]
    return frozenset(row["id"] for row in rows if not row["policy"]["mutates"])


def changes_data(method: str) -> bool:
    """Whether an engine method can change something; one that nobody knows counts so."""
    return method not in _reads()


_FIELD = re.compile(
    r"(?:missing|unknown|duplicate) field `([A-Za-z0-9_]{1,64})`",
)


class EngineRequestInvalid(ValueError):
    """The engine's client could not build the request, so it was not sent."""

    def __init__(self, method: str, text: str) -> None:
        super().__init__(text)
        self.method = method
        found = _FIELD.search(text)
        #: The field that the client named, or all of them.
        self.field = found.group(1) if found else "params"
