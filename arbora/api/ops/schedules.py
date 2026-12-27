"""Schedule operations over the engine's durable job scheduler (ARBORA-OPS-R022.2.6 to R022.2.12).

A schedule is an engine ``AnalyticsJob`` schedule record. Arbora forwards the
caller's verified graph and claims, holds no schedule state, runs no scheduler
loop and does no group or spacing arithmetic: the engine decides ownership,
exclusion and skips, and its refusals keep their own codes.

A schedule whose ``task_kind`` is ``roles.run`` names a ``role_instance_id`` in
its ``spec``. Arbora reads that instance from the engine agent library as the
caller and fills the token budget (from the instance usage limits) and the
exclusion group (the instance id: one active run per role instance) when the
caller gave none; the caller's own values win. No such schedule is saved yet: it refuses
``RUN_LIMIT_NOT_ENFORCED``, because nothing holds a run to the limits of its role
(ARBORA-A2A-R034).
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.invoke.bootstrap import caller_dispatch_graph
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.agent_library import current_entry
from arbora.api.ops.engine_calls import engine_send
from arbora.api.registry import (
    Confirm,
    Effect,
    OpSpec,
    OwnThing,
    PrincipalRule,
    Surface,
)
from arbora.core.run_limit_fields import RUN_LIMIT_NOT_ENFORCED

READ_SCOPE = "loops:read"
CONTROL_SCOPE = "loops:control"
#: The engine's own right for a job; a schedule and ``program.optimize`` both queue one.
JOB_SCOPE = "jobs:write"
#: The engine job op each operation sends, in the ``AnalyticsJob`` op envelope.
_ENGINE_OPS = MappingProxyType(
    {
        "schedules.create": "ScheduleCreate",
        "schedules.update": "ScheduleUpdate",
        "schedules.delete": "ScheduleDelete",
        "schedules.pause": "SchedulePause",
        "schedules.resume": "ScheduleResume",
        "schedules.runs": "ScheduleTicks",
    }
)
_NAME = Field(min_length=1, max_length=128)


class ScheduleRefParams(Params):
    name: str = _NAME


#: The engine's externally tagged schedule forms. Every field is required, and an
#: unknown field is refused (``INVALID_SCHEDULE``).
_SPEC_FORMS: Mapping[str, Mapping[str, type]] = MappingProxyType(
    {
        "interval": MappingProxyType({"every_ms": int, "start_ms": int}),
        "cron": MappingProxyType({"minute": str, "hour": str}),
        "one_shot": MappingProxyType({"at_ms": int}),
    }
)
#: The lowest value of a numeric field; zero where none is named.
_LOWEST = MappingProxyType({"every_ms": 1})
_SPEC_SHAPE = (
    "The timing in one of three forms, every field required: "
    '{"interval": {"every_ms": 60000, "start_ms": 0}}, '
    '{"cron": {"minute": "*/5", "hour": "*"}} (UTC) or {"one_shot": {"at_ms": 0}}. '
    "Times are epoch milliseconds. The target roles.run takes "
    '{"role_instance_id": "..."} instead.'
)


def _refusal(field: str, reason: str) -> OperationRefused:
    return OperationRefused("INVALID_ARGUMENT", {"field": field, "reason": reason})


def _check_field(field: str, name: str, kind: type, body: Mapping[str, Any]) -> None:
    if name not in body:
        raise _refusal(field, "required")
    value = body[name]
    if kind is str:
        if not isinstance(value, str) or not value:
            raise _refusal(field, "a cron field text")
        return
    lowest = _LOWEST.get(name, 0)
    if not isinstance(value, int) or isinstance(value, bool) or value < lowest:
        raise _refusal(field, f"an integer of at least {lowest}")


def _named_form(spec: Any) -> tuple[str, Any]:
    """The one form a spec names, with its body."""
    if isinstance(spec, Mapping) and len(spec) == 1:
        kind, body = next(iter(spec.items()))
        if kind in _SPEC_FORMS:
            return kind, body
    raise _refusal("spec", "one of interval, cron or one_shot")


def _check_form(path: str, form: Mapping[str, type], body: Any) -> None:
    if not isinstance(body, Mapping):
        raise _refusal(path, f"an object with {', '.join(form)}")
    for name, expected in form.items():
        _check_field(f"{path}.{name}", name, expected, body)
    for unknown in sorted(body.keys() - form.keys()):
        raise _refusal(f"{path}.{unknown}", "unknown field")


def schedule_spec(spec: Any) -> Any:
    """The schedule timing in exactly the engine's form, or a refusal naming the field."""
    if isinstance(spec, str):
        return spec
    kind, body = _named_form(spec)
    _check_form(f"spec.{kind}", _SPEC_FORMS[kind], body)
    return spec


class ScheduleResumeParams(ScheduleRefParams):
    seen: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The whole schedule as it was read, unchanged. If somebody has changed it "
            "since, the engine refuses with CONFLICT; read it again and show it."
        ),
    )


class ScheduleWriteParams(Params):
    name: str = _NAME
    task_kind: str = Field(min_length=1, max_length=128)
    spec: dict[str, Any] | str = Field(description=_SPEC_SHAPE)

    period_s: int | None = Field(default=None, ge=0)
    max_run_s: int | None = Field(default=None, ge=0)
    max_tokens: int | None = Field(default=None, ge=0)
    exclusion_group: str | None = Field(default=None, min_length=1, max_length=64)
    min_spacing_s: int | None = Field(default=None, ge=0, le=604_800)


class JobCancelParams(Params):
    job_id: str = Field(
        min_length=1,
        max_length=512,
        description=(
            "The job to cancel: work_item_id of a run in schedules.runs, or job_id "
            "from program.optimize."
        ),
    )


class ScheduleRunsParams(ScheduleRefParams):
    limit: int = Field(default=50, ge=1, le=100)


class ScheduleResult(Params):
    value: dict[str, Any]


def _with_seen(body: dict[str, Any], params: Mapping[str, Any]) -> dict[str, Any]:
    """The body with the schedule that the person saw, when the caller sent it."""
    seen = params.get("seen")
    return body if seen is None else {**body, "seen": seen}


def _body(op_id: str, params: Mapping[str, Any]) -> dict[str, Any]:
    if op_id in ("schedules.create", "schedules.update"):
        return {key: value for key, value in params.items() if value is not None}
    body: dict[str, Any] = {"name": params["name"]}
    if op_id == "schedules.runs":
        body["limit"] = params["limit"]
    return _with_seen(body, params)


ROLE_TARGET = "roles.run"
#: The task kind the engine only queues; no consumer runs it.
AGENT_RUN_TARGET = "agent_run"


def _refuse_agent_run(params: Mapping[str, Any]) -> None:
    """Refuse a schedule whose runs would stay queued and never start."""
    if params.get("task_kind") == AGENT_RUN_TARGET:
        raise OperationRefused(
            "UNAVAILABLE",
            {
                "field": "task_kind",
                "reason": "scheduled agent runs come with the next version",
            },
        )


def _refuse_role_run() -> None:
    """Refuse a schedule of a role: its runs would not be held to the role's limits."""
    raise OperationRefused(RUN_LIMIT_NOT_ENFORCED, {"field": "role_instance_id"})


def _instance_budget(entry: Mapping[str, Any]) -> int | None:
    """The token budget one run of the instance may use, from its usage limits."""
    runtime = entry.get("runtime")
    limits = runtime.get("usage_limits") if isinstance(runtime, Mapping) else None
    if not isinstance(limits, Mapping):
        return None
    parts = [limits.get("input_tokens_limit"), limits.get("output_tokens_limit")]
    ints = [part for part in parts if isinstance(part, int)]
    if len(ints) == len(parts):
        return sum(ints)
    return next(iter(ints), None)


async def _role_defaults(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """Fill the budget and exclusion group from the named role instance binding."""
    spec = params.get("spec")
    instance = spec.get("role_instance_id") if isinstance(spec, Mapping) else None
    if not isinstance(instance, str) or not instance:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "spec.role_instance_id"})
    # An absent instance and a foreign one answer the same ``NOT_FOUND``.
    entry = await current_entry(context, instance)
    filled = dict(params)
    if filled.get("max_tokens") is None:
        filled["max_tokens"] = _instance_budget(entry)
    if filled.get("exclusion_group") is None:
        filled["exclusion_group"] = instance[:64]
    return filled


async def handle_schedule(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Send one schedule job op as the verified caller; the engine owns the answer."""
    engine_op = _ENGINE_OPS[op.id]
    if op.id in ("schedules.create", "schedules.update") and (
        params.get("task_kind") != ROLE_TARGET
    ):
        _refuse_agent_run(params)
        # The engine takes only its tagged timing forms; refuse before it is asked.
        schedule_spec(params.get("spec"))
    if op.id in ("schedules.create", "schedules.update") and (
        params.get("task_kind") == ROLE_TARGET
    ):
        _refuse_role_run()
        params = await _role_defaults(context, params)
    graph = await caller_dispatch_graph(context)
    body = {**_body(op.id, params), "graph": graph}
    answer = await engine_send(
        context,
        "AnalyticsJob",
        {"op": {engine_op: body}},
        idempotent=op.effect is not Effect.READ,
    )
    return {
        "value": dict(answer) if isinstance(answer, Mapping) else {"result": answer}
    }


async def handle_job_cancel(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Cancel one queued or running job; the engine serves only who queued it."""
    answer = await engine_send(
        context,
        "AnalyticsJob",
        {"op": {"Cancel": {"job_id": params["job_id"]}}},
        idempotent=True,
    )
    state = answer.get("state") if isinstance(answer, Mapping) else None
    return {"value": {"job_id": params["job_id"], "state": state}}


def operations() -> tuple[OpSpec, ...]:
    handler = "arbora.api.ops.schedules.handle_schedule"
    common: dict[str, Any] = {
        "result": ScheduleResult,
        "handler": handler,
        "scope": CONTROL_SCOPE,
    }
    return (
        build_write_op(
            op_id="schedules.create",
            summary="Create one owned schedule from an interval, cron or one-shot timing",
            examples=("schedule this task",),
            params=ScheduleWriteParams,
            **common,
        ),
        build_write_op(
            op_id="schedules.update",
            summary="Change one owned schedule and its interval, cron or one-shot timing",
            examples=("change this schedule",),
            params=ScheduleWriteParams,
            **common,
        ),
        build_write_op(
            op_id="schedules.delete",
            summary="Delete one owned schedule",
            examples=("delete this schedule",),
            params=ScheduleRefParams,
            # The engine lets only the owner delete, and an agent under the person's login
            # can not do it. So its person confirms it.
            effect=Effect.DESTRUCTIVE,
            own_thing=OwnThing.CONFIRMED,
            confirm=Confirm.PLAN,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
            surfaces=frozenset(
                {Surface.MCP, Surface.HTTP, Surface.A2A, Surface.CONSOLE}
            ),
            **common,
        ),
        build_write_op(
            op_id="schedules.pause",
            summary="Pause one owned schedule",
            examples=("pause this schedule",),
            params=ScheduleRefParams,
            **common,
        ),
        build_write_op(
            op_id="schedules.resume",
            summary="Resume one owned schedule",
            examples=("resume this schedule",),
            params=ScheduleResumeParams,
            **common,
        ),
        build_write_op(
            op_id="jobs.cancel",
            summary="Cancel one job that your schedule or program.optimize queued",
            examples=("stop this scheduled job",),
            params=JobCancelParams,
            result=ScheduleResult,
            handler="arbora.api.ops.schedules.handle_job_cancel",
            scope=JOB_SCOPE,
        ),
        build_read_op(
            op_id="schedules.runs",
            summary="Show the tick history of one schedule",
            examples=("what did this schedule do",),
            params=ScheduleRunsParams,
            result=ScheduleResult,
            handler=handler,
            scope=READ_SCOPE,
            engine_rights=(JOB_SCOPE,),
        ),
    )


specs = operations

__all__ = [
    "JobCancelParams",
    "ScheduleRefParams",
    "ScheduleResult",
    "ScheduleRunsParams",
    "ScheduleWriteParams",
    "handle_job_cancel",
    "handle_schedule",
    "operations",
    "specs",
]
