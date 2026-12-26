"""Whether an operation asked a connector anything (ARBORA-OPS-R918.28).

A connector's answer or error text can hold a secret that nothing declares, also when it
arrives inside the result of another operation. The outermost operation opens one mark, the
fleet gateway sets it, and the effect journal keeps no result of a marked operation. Tasks
and threads that the operation starts copy the context and share the same mark.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from arbora.core.effect_left import mark_change_left

__all__ = [
    "ConnectorMark",
    "bound_release",
    "bound_tool",
    "connector_asked",
    "connector_mark",
    "error_text_logged",
    "mark_connector_call",
    "same_tool",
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
    mark_change_left()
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


def bound_tool(definition: str, release: str) -> str:
    """What a plan of a connector call is bound to: the tool, and the release that has it.

    ``release`` is the evidence that the connector serves, or empty for one without any.
    """
    served = hashlib.sha256(release.encode()).hexdigest() if release else ""
    return f"{definition}@{served}"


def bound_release(binding: str) -> str:
    """The part of a binding that names the release; empty when it names none."""
    return binding.partition("@")[2]


def same_tool(issued: str, now: str) -> bool:
    """Whether two bindings name the same definition, whatever release it is from."""
    return issued.partition("@")[0] == now.partition("@")[0]
