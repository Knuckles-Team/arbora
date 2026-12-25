"""Evolution loop, schedule and proposal operations (ARBORA-OPS-R022.2.1 to R022.2.5).

The engine keeps every loop's durable state; this module is a facade. Each
operation sends one existing engine method as the verified caller and returns
the engine's answer. Status reads the ``Loops`` ``get`` view, run claims the
``Loops`` lease and enqueues a ``TaskQueueEnqueue`` task that the loop worker
runs (ARBORA-OPS-R022.2.13), and pause is ``AnalyticsJob`` ``SchedulePause``.
A pinned release that lacks one of these shapes refuses ``UNAVAILABLE`` naming
it through the pin-lag guard.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.bootstrap import caller_dispatch_graph
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send
from arbora.api.registry import Confirm, OpSpec
from arbora.api.registry.offer import not_offered
from arbora.core.foreign_words import ForeignWords, Unknown

__all__ = [
    "handle_loops_pause",
    "handle_loops_run",
    "handle_loops_status",
    "handle_proposals_decide",
    "handle_proposals_list",
    "handle_schedules_list",
    "operations",
]

#: The engine replays each write by the idempotency key the pipeline forwards.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "evolution.loops.run": "medulla:TaskQueueEnqueue",
        "evolution.loops.pause": "medulla:AnalyticsJob.SchedulePause",
        "evolution.proposals.decide": "medulla:DecisionLog.review",
    }
)
READ_SCOPE = "loops:read"
CONTROL_SCOPE = "loops:control"
_LOOP_ID = Field(min_length=1, max_length=256)
_PAGE_LIMIT = Field(default=50, ge=1, le=100)


class LoopRefParams(Params):
    loop_id: str = _LOOP_ID


class LoopRunParams(LoopRefParams):
    """A run-now request names the loop only; the engine hosts no loop body."""


class EvolutionPageParams(Params):
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    limit: int = _PAGE_LIMIT


class EvolutionResult(Params):
    value: dict[str, Any]


@not_offered("ARBORA-OPS-R022.2.1")
async def handle_loops_status(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One loop's ``state``, ``last_run_ms`` and ``next_run_ms`` from the engine."""
    answer = await engine_send(
        context, "Loops", {"op": {"op": "get", "loop_id": params["loop_id"]}}
    )
    instance = answer.get("instance") if isinstance(answer, Mapping) else None
    if not isinstance(instance, Mapping) or "state" not in instance:
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    moments = [
        step["at_ms"]
        for step in answer.get("transitions", ())
        if isinstance(step, Mapping) and isinstance(step.get("at_ms"), int)
    ]
    return {
        "value": {
            "state": instance["state"],
            "last_run_ms": max(moments) if moments else None,
            # A next-run instant is derived from the schedule tick history.
            "next_run_ms": None,
        }
    }


#: The engine task queue and kind an arbora worker claims to run a loop body.
LOOP_RUN_QUEUE = "loop_run"


@not_offered("ARBORA-OPS-R022.2.4")
async def handle_loops_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Run one loop now: hold its ``Loops`` lease, then enqueue the run task.

    The engine hosts no loop body. Arbora claims the loop lease and takes the
    run-now receipt from ``TaskQueueEnqueue``; an arbora worker runs the body.
    One idempotency key returns one task id.
    """

    loop_id = params["loop_id"]
    await engine_send(
        context,
        "Loops",
        {"op": {"op": "claim", "loop_id": loop_id}},
        idempotent=True,
    )
    answer = await engine_send(
        context,
        "TaskQueueEnqueue",
        {
            "queue": LOOP_RUN_QUEUE,
            "kind": LOOP_RUN_QUEUE,
            "payload_ref": loop_id,
            "idempotency_key": context.idempotency_key,
        },
        idempotent=True,
    )
    task_id = answer.get("task_id") if isinstance(answer, Mapping) else None
    if not isinstance(task_id, str):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    return {"value": {"task_id": task_id}}


@not_offered("ARBORA-OPS-R022.2.5")
async def handle_loops_pause(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Pause one loop's schedule; pausing a paused loop answers paused again."""
    graph = await caller_dispatch_graph(context)
    answer = await engine_send(
        context,
        "AnalyticsJob",
        {"op": {"SchedulePause": {"name": params["loop_id"], "graph": graph}}},
        idempotent=True,
    )
    return {"value": {"state": _mapping(answer, ("state",))["state"]}}


def _mapping(answer: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    """The engine's reply restricted to its declared keys; anything else is refused."""
    if not isinstance(answer, Mapping) or not all(key in answer for key in keys):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    return {key: answer[key] for key in keys}


def _identity(item: Mapping[str, Any]) -> str:
    return str(item.get("id", item.get("name", "")))


def _decode_cursor(cursor: str | None) -> tuple[int, str] | None:
    if cursor is None:
        return None
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return int(raw[0]), str(raw[1])
    except (ValueError, TypeError, IndexError, binascii.Error):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "cursor"}) from None


def _encode_cursor(item: Mapping[str, Any]) -> str:
    raw = json.dumps([0, _identity(item)]).encode()
    return base64.urlsafe_b64encode(raw).decode()


class ScheduleItem(Params, ForeignWords):
    """One schedule as the engine serves it (ARBORA-OPS-R966): eight keys, no others."""

    id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=256)
    agent_id: str | None = Field(default=None, min_length=1, max_length=256)
    state: Literal["active", "paused", "awaiting_owner"] | Unknown
    expression: str = Field(min_length=1, max_length=1024)
    next_run_ms: int | None = Field(default=None, ge=0, strict=True)
    budget_seconds: int | None = Field(default=None, ge=0, strict=True)
    budget_tokens: int | None = Field(default=None, ge=0, strict=True)


#: The engine's schedule states as ``evolution.schedules.list`` names them.
_SCHEDULE_STATES = MappingProxyType(
    {"enabled": "active", "paused": "paused", "awaiting_owner": "awaiting_owner"}
)


def _schedule_state(word: Any) -> Any:
    return _SCHEDULE_STATES.get(str(word), word)


def _expression(spec: Any) -> str | None:
    """The stored timing as text: one of interval, cron and one_shot with its fields."""
    if not isinstance(spec, Mapping) or not spec:
        return None
    return json.dumps(spec, sort_keys=True, separators=(",", ":"))


def _schedule_item(row: Mapping[str, Any]) -> dict[str, Any]:
    """One engine schedule row as a closed item; a missing or malformed field is refused."""
    try:
        item = ScheduleItem.model_validate(
            {
                "id": row.get("name"),
                "name": row.get("name"),
                "agent_id": row.get("owner"),
                "state": _schedule_state(row.get("state")),
                "expression": _expression(row.get("spec")),
                "next_run_ms": None,
                "budget_seconds": row.get("max_run_s"),
                "budget_tokens": row.get("max_tokens"),
            }
        )
    except ValidationError:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "unexpected engine answer"}
        ) from None
    return item.model_dump(mode="json")


async def handle_schedules_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """This tenant's schedules ordered by name, paged by cursor."""
    graph = await caller_dispatch_graph(context)
    answer = await engine_send(
        context, "AnalyticsJob", {"op": {"ScheduleList": {"graph": graph}}}
    )
    rows = (
        answer.get("schedules", answer.get("items"))
        if isinstance(answer, Mapping)
        else answer
    )
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    # The engine serves no next run in this list, so the name alone orders it.
    ordered = sorted(rows, key=_identity)
    after = _decode_cursor(params.get("cursor"))
    if after is not None:
        ordered = [row for row in ordered if (0, _identity(row)) > after]
    page = ordered[: params["limit"]]
    more = len(ordered) > len(page)
    return {
        "value": {
            "items": [_schedule_item(row) for row in page],
            "next_cursor": _encode_cursor(page[-1]) if more else None,
        }
    }


_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_Text = Field(min_length=1, max_length=256)


class RunCoverage(Params):
    expected_runs: int = Field(ge=0, strict=True)
    recorded_runs: int = Field(ge=0, strict=True)
    missing_runs: int = Field(ge=0, strict=True)


class MetricWindow(Params):
    start_ms: int = Field(strict=True)
    end_ms: int = Field(strict=True)


class ProposalItem(Params, ForeignWords):
    """One proposal row as the engine serves it (ARBORA-OPS-R981); nothing is defaulted."""

    foreign = ("progress_state",)

    id: str
    state: str
    digest: str
    revision: int = Field(ge=0, strict=True)
    subject_kind: str
    technique: str | None = _Text
    arm: str | None = _Text
    config_digest: str | None = _Text
    source_run_ids: list[str] = Field(max_length=200)
    trace_digests: list[str] = Field(max_length=200)
    progress_state: Literal["awaiting_runs", "measuring", "evaluated"] | Unknown
    coverage: RunCoverage
    metric_window: MetricWindow | None
    schema_revision: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def _traces_match_runs(self) -> ProposalItem:
        if len(self.trace_digests) != len(self.source_run_ids) or not all(
            _HEX64.match(digest) for digest in self.trace_digests
        ):
            raise ValueError("one 64-hex trace digest for each source run id")
        return self


def _proposal_item(row: Any) -> dict[str, Any]:
    """One engine row as a closed item; a missing or malformed field refuses ``UNAVAILABLE``."""
    try:
        if not isinstance(row, Mapping):
            raise ValueError("a proposal row is a mapping")
        known = {key: row[key] for key in ProposalItem.model_fields if key in row}
        item = ProposalItem.model_validate({**known, "state": row.get("stage")})
    except (ValidationError, ValueError):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "unexpected engine answer"}
        ) from None
    return item.model_dump(mode="json")


async def handle_proposals_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """This tenant's revision proposals with runs, progress and metric keys, paged by cursor."""
    request: dict[str, Any] = {"limit": params["limit"]}
    if params.get("cursor") is not None:
        request["cursor"] = params["cursor"]
    answer = await engine_send(context, "RevisionProposalList", {"request": request})
    rows = answer.get("rows") if isinstance(answer, Mapping) else None
    if not isinstance(rows, list):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    items = [_proposal_item(row) for row in rows]
    _emit_stage_changes(str(context.caller.tenant), items)
    return {"value": {"items": items, "next_cursor": answer.get("next_cursor")}}


def _emit_stage_changes(tenant: str, items: list[dict[str, Any]]) -> None:
    """One ``evolution_proposal`` event for each proposal whose stage changed since the last read."""
    from arbora.observer.emit import ObserverKind, emit
    from arbora.observer.proposal_stages import STAGES, proposal_iri

    stages = {item["id"]: item["state"] for item in items}
    for proposal, stage in STAGES.observe(tenant, stages):
        emit(
            ObserverKind.EVOLUTION_PROPOSAL,
            proposal_iri(proposal),
            stage,
            tenant=tenant,
        )


class ProposalDecideParams(Params):
    proposal_id: str = Field(min_length=1, max_length=256)
    decision: Literal["approve", "veto"]
    proposal_digest: str = Field(min_length=1, max_length=256)
    reason: str = Field(min_length=1, max_length=1024)


#: Engine review refusals and the closed Arbora codes they map to (ARBORA-OPS-R962).
_REVIEW_REFUSALS: Mapping[str, str] = MappingProxyType(
    {
        "REVISION_NOT_FOUND": "NOT_FOUND",
        "REVISION_DIGEST_MISMATCH": "PLAN_MISMATCH",
        "TRANSITION_REFUSED": "TRANSITION_REFUSED",
        "REVIEW_SELF_APPROVAL": "SELF_APPROVAL",
    }
)


async def handle_proposals_decide(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Record one reviewer's decision; the engine owns the stage transition.

    ``approve`` moves an ``evaluated`` revision to ``published`` and ``veto`` moves it to
    ``retired``. Arbora applies no machine of its own; an engine without the review arm
    refuses ``UNAVAILABLE`` and nothing changes.
    """
    from arbora.observer.emit import ObserverKind, emit
    from arbora.observer.proposal_stages import STAGES, proposal_iri

    try:
        answer = await engine_send(
            context,
            "DecisionLog",
            {
                "op": {
                    "op": "review",
                    "tenant_id": str(context.caller.tenant),
                    "review": {
                        "revision_id": params["proposal_id"],
                        "decision": params["decision"],
                        "digest": params["proposal_digest"],
                        "reason": params["reason"],
                    },
                }
            },
            idempotent=True,
        )
    except EngineRefusal as refused:
        mapped = _REVIEW_REFUSALS.get(refused.code)
        if mapped is None or mapped == refused.code:
            raise  # an engine code the contract already names stays the engine's
        raise OperationRefused(mapped, {"engine_code": refused.code}) from None
    stage = answer.get("stage") if isinstance(answer, Mapping) else None
    receipt = (
        answer.get("receipt_ref", answer.get("receipt_id"))
        if isinstance(answer, Mapping)
        else None
    )
    if not isinstance(stage, str) or not isinstance(receipt, str):
        raise OperationRefused("UNAVAILABLE", {"reason": "unexpected engine answer"})
    digest = answer.get("digest", params["proposal_digest"])
    tenant = str(context.caller.tenant)
    STAGES.record(tenant, {params["proposal_id"]: stage})
    emit(
        ObserverKind.EVOLUTION_PROPOSAL,
        proposal_iri(params["proposal_id"]),
        stage,
        attrs={"decision": params["decision"]},
        tenant=tenant,
    )
    return {
        "value": {
            "id": params["proposal_id"],
            "state": stage,
            "digest": digest,
            "receipt_ref": receipt,
        }
    }


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.evolution"
    return (
        build_read_op(
            op_id="evolution.loops.status",
            summary="Show one evolution loop's state and run times",
            examples=("what is this loop doing",),
            params=LoopRefParams,
            result=EvolutionResult,
            handler=f"{module}.handle_loops_status",
            scope=READ_SCOPE,
        ),
        build_read_op(
            op_id="evolution.schedules.list",
            summary="List this tenant's schedules",
            examples=("list the loop schedules",),
            params=EvolutionPageParams,
            result=EvolutionResult,
            handler=f"{module}.handle_schedules_list",
            scope=READ_SCOPE,
            engine_rights=("jobs:write",),
        ),
        build_read_op(
            op_id="evolution.proposals.list",
            summary="List this tenant's revision proposals",
            examples=("list the evolution proposals",),
            params=EvolutionPageParams,
            result=EvolutionResult,
            handler=f"{module}.handle_proposals_list",
            scope=READ_SCOPE,
        ),
        build_write_op(
            op_id="evolution.proposals.decide",
            summary="Approve or veto one evaluated evolution proposal",
            examples=("approve this proposal", "veto this proposal"),
            params=ProposalDecideParams,
            result=EvolutionResult,
            handler=f"{module}.handle_proposals_decide",
            scope=CONTROL_SCOPE,
            confirm=Confirm.PLAN,
        ),
        build_write_op(
            op_id="evolution.loops.run",
            summary="Request one run of an evolution loop",
            examples=("run this loop now",),
            params=LoopRunParams,
            result=EvolutionResult,
            handler=f"{module}.handle_loops_run",
            scope=CONTROL_SCOPE,
        ),
        build_write_op(
            op_id="evolution.loops.pause",
            summary="Pause one evolution loop",
            examples=("pause this loop",),
            params=LoopRefParams,
            result=EvolutionResult,
            handler=f"{module}.handle_loops_pause",
            scope=CONTROL_SCOPE,
        ),
    )
