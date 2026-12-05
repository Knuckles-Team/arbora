"""The served observer event stream (ARBORA-OPS-R960.1; the id is observer.events.list because events.list is the market read).

``events.list`` is one cursor read over the tenant observer log. The engine stores,
orders and pages the events; this handler sends one ``ObserverList`` request as the
verified caller and maps the page. Arbora keeps no event table of its own.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import FrozenState, Params, build_read_op
from arbora.api.ops.engine_calls import engine_send, rfc3339
from arbora.api.registry import OpSpec
from arbora.observer.emit import ObserverKind

__all__ = ["handle_events_list", "operations"]

SCOPE = "events:read"
LIST_METHOD = "ObserverList"
_Kind = ObserverKind


class EventsListParams(Params):
    kinds: list[_Kind] | None = Field(default=None, max_length=len(_Kind))
    after_seq: int | None = Field(default=None, ge=0, strict=True)
    limit: int = Field(default=200, ge=1, le=500, strict=True)


class ObserverEventRow(FrozenState):
    seq: int
    kind: _Kind
    at: str
    subject: str
    state: str
    refusal: str
    attrs: dict[str, str]


class EventsListResult(Params):
    events: list[ObserverEventRow]
    next_after_seq: int | None


def _row(raw: Any) -> ObserverEventRow:
    if not isinstance(raw, Mapping):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    try:
        return ObserverEventRow(
            seq=raw["seq"],
            kind=raw["kind"],
            at=rfc3339(int(raw["at_ms"])),
            subject=raw.get("subject") or "",
            state=raw.get("state") or "",
            refusal=raw.get("refusal") or "",
            attrs={str(k): str(v) for k, v in (raw.get("attrs") or {}).items()},
        )
    except (KeyError, ValueError, TypeError):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "unexpected engine answer"}
        ) from None


async def handle_events_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One page of observer events as the verified tenant actor; a refusal passes through."""
    request: dict[str, Any] = {"limit": params["limit"]}
    if params.get("kinds"):
        request["kinds"] = [
            str(getattr(kind, "value", kind)) for kind in params["kinds"]
        ]
    if params.get("after_seq") is not None:
        request["after_seq"] = params["after_seq"]
    answer = await engine_send(context, LIST_METHOD, request)
    rows = answer.get("events") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    return EventsListResult(
        events=[_row(row) for row in rows],
        next_after_seq=answer.get("next_after_seq"),
    ).model_dump(mode="json")


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="observer.events.list",
            summary="List observer events by kind, paged by sequence",
            examples=("what happened recently", "list the observer events"),
            params=EventsListParams,
            result=EventsListResult,
            handler="arbora.api.ops.observer_events.handle_events_list",
            scope=SCOPE,
        ),
    )


specs = operations
