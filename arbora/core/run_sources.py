"""What a run has read, and by whom it works, for its memory (ARBORA-FLEET-R170.7).

The host opens one record with each attempt of a run. The invoke pipeline notes every
operation of the run there, and the host every tool that does not pass the pipeline. So the
question what may be remembered is answered by what the run did, never by its model.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

__all__ = ["CONNECTOR", "RunSources", "current_sources", "note_source", "run_sources"]

#: Stands before the name of a connector among the sources.
CONNECTOR = "connector:"
_CONNECTOR_CALL = "fleet.call"


@dataclass(eq=False)
class RunSources:
    """The sources of one run. Its tasks share the record."""

    agent: str
    run_id: str
    #: False for a run that was taken up again: nobody can say what it read before.
    known: bool = True
    outer: RunSources | None = field(default=None, repr=False)
    names: set[str] = field(default_factory=set)
    #: The folder of a person that the run works in, with its mark after a secret file.
    folder: Any = field(default=None, repr=False)
    #: What the person has to read below the answer of this run.
    notice: str = ""

    def note(self, name: str) -> None:
        """Count ``name`` for this run and for every run that waits for it."""
        self.names.add(name)
        if self.outer is not None:
            self.outer.note(name)


_current: ContextVar[RunSources | None] = ContextVar("arbora_run_sources", default=None)


@contextmanager
def run_sources(
    agent: str, run_id: str | None, *, known: bool, task: str = ""
) -> Iterator[RunSources]:
    """The record of the run that works in this block; ``task`` names one without an id."""
    opened = RunSources(agent, run_id or task, known=known, outer=_current.get())
    token = _current.set(opened)
    try:
        yield opened
    finally:
        _current.reset(token)


def current_sources() -> RunSources | None:
    """The record of the run that works here; ``None`` outside of one."""
    return _current.get()


def note_source(op_id: str, arguments: Mapping[str, Any]) -> None:
    """Note one operation of the run that works here; a connector by its own name."""
    held = _current.get()
    if held is not None:
        server = f"{CONNECTOR}{arguments.get('server')}"
        held.note(server if op_id == _CONNECTOR_CALL else op_id)
