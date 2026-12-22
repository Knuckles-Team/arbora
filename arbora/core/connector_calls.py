"""Whether an operation asked a connector anything (ARBORA-OPS-R918.28).

A connector's answer or error text can hold a secret that nothing declares, also when it
arrives inside the result of another operation. The outermost operation opens one mark, the
fleet gateway sets it, and the effect journal keeps no result of a marked operation. Tasks
and threads that the operation starts copy the context and share the same mark.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

__all__ = [
    "ConnectorMark",
    "connector_asked",
    "connector_mark",
    "error_text_logged",
    "mark_connector_call",
]


@dataclass(slots=True)
class ConnectorMark:
    """Set once a connector was asked, and never cleared."""

    asked: bool = False
    #: The operator lists the server as one that holds secrets: no error text is logged.
    silent: bool = False


_mark: ContextVar[ConnectorMark | None] = ContextVar(
    "arbora_connector_mark", default=None
)


@contextmanager
def connector_mark(*, asked: bool = False) -> Iterator[ConnectorMark]:
    """The mark of the running operation; an inner operation shares the outer one."""
    found = _mark.get()
    if found is not None:
        found.asked = found.asked or asked
        yield found
        return
    found = ConnectorMark(asked)
    token = _mark.set(found)
    try:
        yield found
    finally:
        _mark.reset(token)


def mark_connector_call(*, silent: bool = False) -> None:
    """Say that a connector is asked now, and whether its error text stays unlogged."""
    found = _mark.get()
    if found is not None:
        found.asked = True
        found.silent = found.silent or silent


def error_text_logged() -> bool:
    """Whether the text of a connector's failure may go to the log."""
    found = _mark.get()
    return found is None or not found.silent


def connector_asked() -> bool:
    """Whether the running operation asked a connector."""
    found = _mark.get()
    return found is not None and found.asked
