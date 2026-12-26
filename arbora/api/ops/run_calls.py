"""``runs.calls``: which operations and tools an own run called, and how each call ended.

The record says when arbora asked a person, and when the bypass of a person answered in
their place (ARBORA-OPS-R916.2). It holds no argument and no answer of a call.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, bound_service, build_read_op
from arbora.api.ops.run_replay import MAX_HISTORY_EVENTS, RunReadParams
from arbora.api.registry import OpSpec
from arbora.core.call_ending import CallEnding

__all__ = [
    "RunCall",
    "RunCallsParams",
    "RunCallsResult",
    "handle_runs_calls",
    "operations",
    "project_call",
    "specs",
]


class RunCallsParams(RunReadParams):
    offset: int = Field(default=0, ge=0, lt=MAX_HISTORY_EVENTS, strict=True)
    limit: int = Field(default=200, ge=1, le=1000, strict=True)


class RunCall(Params):
    """One call of a run, without what it said and what it got."""

    #: The intent tool of the run, for example ``act``.
    name: str = Field(max_length=256)
    op: str = Field(max_length=256)
    #: The connector and its tool; empty for an operation of arbora.
    server: str = Field(max_length=256)
    tool: str = Field(max_length=256)
    #: Only ``ok`` is a call that was done.
    outcome: CallEnding
    #: The code of a call that was not done.
    error_code: str | None = None
    approval_id: str | None = None
    #: The question whose approval this call used, also when another run sent it.
    answers: str | None = None
    #: The person whose bypass answered a question of this call, so nobody was asked.
    bypass_of: str | None = None
    #: The person on whose yes this one call was carried out for the starter of the run,
    #: with the starter's rights and outside of the run's delegation.
    approved_by: str | None = None
    at_ms: int = Field(ge=0)


class RunCallsResult(Params):
    run_id: str
    calls: list[RunCall]
    has_more: bool


def _named(kept: Mapping[str, Any], *fields: str) -> dict[str, Any]:
    """The kept fields; an empty one says nothing."""
    return {name: kept.get(name) or None for name in fields}


def project_call(payload: str) -> dict[str, Any]:
    """The public facts of one kept ``tool_call`` record."""
    kept = json.loads(payload)
    return RunCall(
        name=str(kept.get("tool_name") or ""),
        op=str(kept.get("op") or ""),
        server=str(kept.get("server") or ""),
        tool=str(kept.get("tool") or ""),
        outcome=CallEnding(kept["outcome"]),
        error_code=kept.get("error") or None,
        answers=kept.get("answers"),
        **_named(kept, "approval_id", "bypass_of", "approved_by"),
        at_ms=int(kept.get("at_ms") or 0),
    ).model_dump(mode="json")


async def handle_runs_calls(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The calls of the caller's own run; for anyone else there is no such run."""
    request = RunCallsParams.model_validate(dict(params))
    reader = bound_service(
        context, "run_trace_reader", reason="the run records are not composed"
    )
    kept = await reader.calls(context=context, request=request)
    if kept is None:
        raise OperationRefused("RUN_NOT_FOUND", {})
    calls = [project_call(payload) for payload in kept[request.offset :]]
    return {
        "run_id": request.run_id,
        "calls": calls[: request.limit],
        "has_more": len(calls) > request.limit,
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="runs.calls",
            summary="Read which tools an own run called, what it asked and which bypass answered",
            examples=("which tools did this run call, and was somebody asked",),
            params=RunCallsParams,
            result=RunCallsResult,
            handler="arbora.api.ops.run_calls.handle_runs_calls",
            scope="kg:read",
        ),
    )


specs = operations
