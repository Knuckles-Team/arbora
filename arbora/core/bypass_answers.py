"""Who answered the questions of one call (ARBORA-OPS-R918.29, ARBORA-A2A-R001.2.2.6).

The record of an agent run names the bypass and its owner at each call that it let through,
and the person on whose yes a call was carried out for the starter of the run. The place
that approves and the place that writes the record are far apart, so the call carries a note
between them.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

__all__ = [
    "CallAnswers",
    "answer_fields",
    "call_answers",
    "note_approval",
    "note_bypass",
]


@dataclass(frozen=True, slots=True)
class CallAnswers:
    """The people who answered for one call, each once."""

    #: Their bypass approved it, so nobody was asked.
    bypass: list[str] = field(default_factory=list)
    #: They said yes, and it was carried out for the starter outside of the delegation.
    approved: list[str] = field(default_factory=list)


_ANSWERED: ContextVar[CallAnswers | None] = ContextVar(
    "arbora_call_answers", default=None
)


def answer_fields(answers: CallAnswers | None) -> dict[str, str]:
    """The two fields of the record of one call."""
    said = answers or CallAnswers()
    return {
        "bypass_of": ", ".join(said.bypass),
        "approved_by": ", ".join(said.approved),
    }


@contextmanager
def call_answers() -> Iterator[CallAnswers]:
    """Who answered inside the block."""
    answers = CallAnswers()
    token = _ANSWERED.set(answers)
    try:
        yield answers
    finally:
        _ANSWERED.reset(token)


def _once(people: list[str], person: str) -> None:
    if person not in people:
        people.append(person)


def note_bypass(person: str) -> None:
    """The bypass of ``person`` answered; outside of a followed call this does nothing."""
    if answers := _ANSWERED.get():
        _once(answers.bypass, person)


def note_approval(person: str) -> None:
    """``person`` said yes to the call that is carried out now for the run's starter."""
    if answers := _ANSWERED.get():
        _once(answers.approved, person)
