"""Which operations this release offers (ARBORA-OPS-R931).

An operation that would refuse every call is not offered: no transport lists it
and none can call it. Three facts decide it, and all come from the program:

* its handler carries the :func:`not_offered` mark, or
* it needs an engine permission that the pinned engine catalog does not have yet
  (:mod:`arbora.api.registry.pending_scopes`), or
* it is an engine method that no person can use yet
  (:data:`NOT_SERVED_METHODS`).

The registry factory applies the rule once. Removing the mark, or a pinned
engine that has the permission, offers the operation again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import TypeVar

Handler = TypeVar("Handler", bound=Callable[..., object])

_MARK = "__arbora_not_offered__"

#: Methods of the engine catalog that a person can not use yet, each with the row it waits on:
#: no engine serves it, or nobody but arbora itself can read what it writes.
NOT_SERVED_METHODS: Mapping[str, str] = MappingProxyType(
    {
        "EnrichDocument": "ARBORA-OPS-R908.1",
        "MeasureIngestThroughput": "MEDULLA-REPO-INGEST-R006.1",
    }
)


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


__all__ = ["NOT_SERVED_METHODS", "not_offered", "not_offered_row"]
