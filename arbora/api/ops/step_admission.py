"""The execution door of an automated playbook step (ARBORA-OPS-R070.2).

Every proposed write needs a per-run human receipt (``approvals.receipt.spend``). One
exception exists, and the host enforces it here. A step whose declared class is
``recoverable_disruption`` (a restart, stop, start, reboot, scale or reload) runs without a
per-run receipt only as a step of a playbook that is tested, human approved and
auto-runnable, and only when that approval names the exact tool, covers the target and
carries a run limit, a health check after each step and a stop at the first failure.

The class comes from the tool declaration, read through the ``tool_declarations`` service.
A tool with no declared class, any other declared class (irreversible loss, money
movement) and an unbound declaration service are all irreversible: they refuse
``APPROVAL_REQUIRED`` whatever the playbook says. The playbook approval is read through the
``playbook_approvals`` service and every field is checked here; an answer from it never
lifts the class. An unbound approval service refuses ``UNAVAILABLE`` and the step stops.
The run counter and the stop mark are one engine node per run, moved by compare and set.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeGuard

import msgpack
from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.engine_calls import (
    PROCESS_SCOPE,
    engine_send_as_process,
    governance_record,
)
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Executor,
    Idempotency,
    OpSpec,
    PrincipalRule,
    SubjectRef,
    SubjectSource,
    Verb,
)

SCOPE = "agent:decision-write"
RECOVERABLE = "recoverable_disruption"
_NODE_TYPE = "PlaybookRun"


class StepAdmitParams(_common.Params):
    playbook_id: str = Field(min_length=1, max_length=256)
    run_id: str = Field(min_length=1, max_length=256)
    server: str = Field(min_length=1, max_length=256)
    tool: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=512)


class StepReportParams(_common.Params):
    playbook_id: str = Field(min_length=1, max_length=256)
    run_id: str = Field(min_length=1, max_length=256)
    healthy: bool


class StepResult(_common.Params):
    value: dict[str, Any]


def run_node_id(tenant: str, playbook_id: str, run_id: str) -> str:
    return f"playbook-run:{tenant}:{playbook_id}:{run_id}"


def _pack(value: Mapping[str, Any]) -> bytes:
    return msgpack.packb(dict(value), use_bin_type=True)


def _refuse(code: str, reason: str) -> OperationRefused:
    return OperationRefused(code, {"reason": reason})


async def declared_class(context: Any, server: str, tool: str) -> str:
    """The class the tool declares; anything undeclared is irreversible."""
    reader = context.services.get("tool_declarations")
    if reader is None:
        return "irreversible"
    declared = await reader.effect_class(context, server, tool)
    return declared if isinstance(declared, str) and declared else "irreversible"


_FLAGS = (
    "tested",
    "human_approved",
    "auto_runnable",
    "health_check",
    "stop_on_failure",
)


def _names(approval: Mapping[str, Any], params: Mapping[str, Any]) -> str | None:
    """The reason an approval does not name this tool and target, or ``None``."""
    if f"{params['server']}/{params['tool']}" not in (approval.get("operations") or ()):
        return "operation_not_named"
    if params["target"] not in (approval.get("scope") or ()):
        return "target_outside_scope"
    return None


def _checked_approval(approval: Any, params: Mapping[str, Any], tenant: str) -> int:
    """The run limit of an approval that names this tool and target, or the refusal."""
    if not isinstance(approval, Mapping) or approval.get("tenant_id") != tenant:
        raise _refuse("APPROVAL_REQUIRED", "no_playbook_approval")
    if any(approval.get(flag) is not True for flag in _FLAGS):
        raise _refuse("APPROVAL_REQUIRED", "playbook_not_auto_runnable")
    unnamed = _names(approval, params)
    if unnamed is not None:
        raise _refuse("APPROVAL_REQUIRED", unnamed)
    limit = approval.get("run_limit")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise _refuse("APPROVAL_REQUIRED", "no_run_limit")
    return limit


def _is_run_of(props: Any, tenant: str) -> TypeGuard[dict[str, Any]]:
    return (
        props is not None
        and props.get("type") == _NODE_TYPE
        and props.get("tenant_id") == tenant
    )


async def _run_node(context: Any, node_id: str, tenant: str) -> dict[str, Any]:
    props = await governance_record(context, node_id)
    if _is_run_of(props, tenant):
        return props
    raise _refuse("UNAVAILABLE", "the run record is unreadable")


async def _count_step(
    context: Any, params: Mapping[str, Any], tenant: str, limit: int
) -> int:
    node_id = run_node_id(tenant, params["playbook_id"], params["run_id"])
    fresh = {"type": _NODE_TYPE, "tenant_id": tenant, "runs": 0, "state": "running"}
    await engine_send_as_process(
        context,
        "CreateNodeIfAbsent",
        {"node_id": node_id, "properties_msgpack": _pack(fresh)},
    )
    run = await _run_node(context, node_id, tenant)
    if run.get("state") != "running":
        raise _refuse("APPROVAL_REQUIRED", "run_stopped")
    runs = int(run.get("runs", 0))
    if runs >= limit:
        raise _refuse("RESOURCE_LIMIT", "the approved run limit is spent")
    moved = await engine_send_as_process(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": node_id,
            "conditions_msgpack": _pack({"runs": runs, "state": "running"}),
            "updates_msgpack": _pack({"runs": runs + 1}),
        },
    )
    if moved is not True:
        raise _refuse("PLAN_CONSUMED", "the run moved; ask again")
    return runs + 1


async def handle_step_admit(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Admit one recoverable step of an approved playbook, or stop it."""
    if await declared_class(context, params["server"], params["tool"]) != RECOVERABLE:
        raise _refuse("APPROVAL_REQUIRED", "a per-run receipt is required")
    approvals = context.services.get("playbook_approvals")
    if approvals is None:
        raise _refuse("UNAVAILABLE", "no playbook approval authority is bound")
    tenant = str(context.caller.tenant)
    approval = await approvals.approval(context, params["playbook_id"])
    limit = _checked_approval(approval, params, tenant)
    number = await _count_step(context, params, tenant, limit)
    return {"value": {"admitted": True, "run_number": number, "health_check": True}}


async def handle_step_report(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Record the health check after a step; a failure stops the run."""
    tenant = str(context.caller.tenant)
    node_id = run_node_id(tenant, params["playbook_id"], params["run_id"])
    await _run_node(context, node_id, tenant)
    if not params["healthy"]:
        await engine_send_as_process(
            context,
            "CompareAndSetNodeFields",
            {
                "node_id": node_id,
                "conditions_msgpack": _pack({"state": "running"}),
                "updates_msgpack": _pack({"state": "stopped"}),
            },
        )
    return {"value": {"stopped": not params["healthy"]}}


def _op(op_id: str, summary: str, params: Any, handler: str) -> OpSpec:
    return OpSpec(
        id=op_id,
        verb=Verb.ACT,
        summary=summary,
        examples=(summary.lower(),),
        params=params,
        result=StepResult,
        binding=Composite(handler=f"arbora.api.ops.step_admission.{handler}"),
        scopes=frozenset({SCOPE}),
        executor_scopes=frozenset({PROCESS_SCOPE}),
        effect=Effect.WRITE,
        executor=Executor.SERVICE,
        principals=PrincipalRule.SERVICE_ONLY,
        subject=SubjectRef(source=SubjectSource.CALLER_TENANT),
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.IDENTITY_CHAIN,
        confirm=Confirm.NONE,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _op(
            "approvals.step.admit",
            "Admit one recoverable step of an approved playbook run",
            StepAdmitParams,
            "handle_step_admit",
        ),
        _op(
            "approvals.step.report",
            "Report the health check after a playbook step",
            StepReportParams,
            "handle_step_report",
        ),
    )


specs = operations

__all__ = [
    "declared_class",
    "handle_step_admit",
    "handle_step_report",
    "operations",
    "run_node_id",
    "specs",
]
