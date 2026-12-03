"""Served operation ``observer.events.list`` (ARBORA-OPS-R960.1).

One cursor read over the tenant observer log. The engine stores and pages the
events; this handler sends one ``ObserverList`` request as the verified caller
and maps the page. A cursor below the retained window keeps the engine's own
``CURSOR_EXPIRED`` refusal. The finance read keeps the id ``events.list``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field

from arbora.api.ops import _common
from arbora.api.ops.engine_calls import engine_send, rfc3339, unavailable
from arbora.api.registry import OpSpec

#: The engine method of the observer log read (MEDULLA-IDENTITY-R023.16).
LIST_METHOD = "ObserverList"

OBSERVER_KINDS: tuple[str, ...] = (
    "admission",
    "release_gate",
    "ci_gate",
    "alert",
    "security_audit",
    "remediation",
    "evolution_proposal",
    "a2a_handoff",
    "sandbox",
    "query",
    "decision",
)
ObserverKind = Literal[
    "admission",
    "release_gate",
    "ci_gate",
    "alert",
    "security_audit",
    "remediation",
    "evolution_proposal",
    "a2a_handoff",
    "sandbox",
    "query",
    "decision",
]


class ObserverEventsListParams(_common.Params):
    kinds: list[ObserverKind] | None = Field(default=None, max_length=11)
    after_seq: int | None = Field(default=None, ge=0)
    limit: int = Field(default=200, ge=1, le=500)


class ObserverEvent(_common.Params):
    seq: int = Field(ge=0)
    kind: ObserverKind
    at: str
    subject: str | None = None
    state: str | None = None
    refusal: str | None = None
    attrs: dict[str, str] = Field(default_factory=dict)


class ObserverEventsListResult(_common.Params):
    events: list[ObserverEvent]
    next_after_seq: int | None = None


def _event(raw: Any) -> dict[str, Any]:
    """One engine event as the served shape; a malformed event is unavailable."""
    if not isinstance(raw, Mapping):
        raise unavailable("engine result malformed")
    seq, at_ms, kind = raw.get("seq"), raw.get("at_ms"), raw.get("kind")
    if type(seq) is not int or type(at_ms) is not int or kind not in OBSERVER_KINDS:
        raise unavailable("engine result malformed")
    attrs = raw.get("attrs") or {}
    if not isinstance(attrs, Mapping):
        raise unavailable("engine result malformed")
    return {
        "seq": seq,
        "kind": kind,
        "at": rfc3339(at_ms),
        "subject": raw.get("subject"),
        "state": raw.get("state"),
        "refusal": raw.get("refusal"),
        # The engine's attributes pass through unchanged (ARBORA-OPS-R976).
        "attrs": {str(key): str(value) for key, value in attrs.items()},
    }


async def handle_observer_events_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Page the tenant observer log as the verified caller."""
    request: dict[str, Any] = {"limit": params.get("limit", 200)}
    if params.get("kinds"):
        request["kinds"] = list(params["kinds"])
    if params.get("after_seq") is not None:
        request["after_seq"] = params["after_seq"]
    page = await engine_send(context, LIST_METHOD, {"request": request})
    if not isinstance(page, Mapping) or not isinstance(page.get("events"), list):
        raise unavailable("engine result malformed")
    next_seq = page.get("next_after_seq")
    if next_seq is not None and type(next_seq) is not int:
        raise unavailable("engine result malformed")
    return {
        "events": [_event(raw) for raw in page["events"]],
        "next_after_seq": next_seq,
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        _common.build_read_op(
            op_id="observer.events.list",
            summary="Page the tenant observer events in order",
            examples=("show recent observer events", "list ci gate events after 40"),
            params=ObserverEventsListParams,
            result=ObserverEventsListResult,
            handler="arbora.api.ops.observer_events.handle_observer_events_list",
            scope="events:read",
        ),
    )


specs = operations

__all__ = [
    "OBSERVER_KINDS",
    "ObserverEventsListParams",
    "ObserverEventsListResult",
    "handle_observer_events_list",
    "operations",
    "specs",
]
