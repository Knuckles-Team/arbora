"""Whose bypass answered the questions of one call (ARBORA-OPS-R918.29).

The record of an agent run names the bypass and its owner at each call that it let through.
The place that approves and the place that writes the record are far apart, so the call
carries a note between them.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

__all__ = ["bypass_answers", "note_bypass"]

_ANSWERED: ContextVar[list[str] | None] = ContextVar(
    "arbora_bypass_answers", default=None
)


@contextmanager
def bypass_answers() -> Iterator[list[str]]:
    """The people whose bypass approved something inside the block, each once."""
    people: list[str] = []
    token = _ANSWERED.set(people)
    try:
        yield people
    finally:
        _ANSWERED.reset(token)


def note_bypass(person: str) -> None:
    """The bypass of ``person`` answered; outside of a followed call this does nothing."""
    people = _ANSWERED.get()
    if people is not None and person not in people:
        people.append(person)
