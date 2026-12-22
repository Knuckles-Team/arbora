"""Which operations this release offers (ARBORA-OPS-R931).

An operation that would refuse every call is not offered: no transport lists it
and none can call it. Two facts decide it, and both come from the program:

* its handler carries the :func:`not_offered` mark, or
* it needs an engine permission that the pinned engine catalog does not have yet
  (:mod:`arbora.api.registry.pending_scopes`).

The registry factory applies the rule once. Removing the mark, or a pinned
engine that has the permission, offers the operation again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

Handler = TypeVar("Handler", bound=Callable[..., object])

_MARK = "__arbora_not_offered__"


def not_offered(row: str) -> Callable[[Handler], Handler]:
    """Mark a handler that cannot succeed yet with the row that will change that."""

    def mark(handler: Handler) -> Handler:
        setattr(handler, _MARK, row)
        return handler

    return mark


def not_offered_row(handler: object) -> str | None:
    """The row a marked handler waits on, or ``None`` when its operation is offered."""
    row = getattr(handler, _MARK, None)
    return row if isinstance(row, str) else None


__all__ = ["not_offered", "not_offered_row"]
