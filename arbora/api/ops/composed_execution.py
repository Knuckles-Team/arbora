"""Composed execution: one operation runs caller program text over the tools
the caller is admitted to.

ARBORA-PTE-R001 to R006 (slice one). The operation declares ``execution.run``
(verb ``act``, effect write, audit event, scope ``mcp:delegate``, HTTP
``POST /api/v1/execution/run``) and rides the one invoke pipeline like every
other served operation: validation, authorization, the op-level audit event
and the effect journal's replay ownership are the pipeline's.

The handler computes the admitted tool set at invoke time -- each requested
name is resolved through the fleet gateway's admission, the same projection
the catalog operations use (ARBORA-PTE-R002) -- spawns one dedicated worker
through :mod:`arbora.execution.supervisor`, and governs every in-program call
exactly as ``fleet.call`` governs a direct call: the same gateway decision, the
same capacity partition, one privacy-safe record per call (ARBORA-PTE-R003).
Program text never reaches a transport: the worker bridges admitted tool names
only and the host resolves each name through the invoke-time admitted table.
Destructive-effect items refuse inside programs by item name (ARBORA-PTE-R005)
and a program cannot manufacture a plan confirmation: the bridge carries a tool
name and arguments, never an approval reference.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import FleetCaller, Params
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    HttpShape,
    Idempotency,
    OpSpec,
    Verb,
)
from arbora.execution.supervisor import (
    WorkerCrashed,
    WorkerOutcome,
    WorkerSupervisor,
    WorkerTimeout,
    WorkerUnavailable,
)
from arbora.observability.trace_ontology import tool_call_properties, trace_id


class ProgramBudget(BaseModel):
    """The run's budgets; a caller may lower, never raise, the host ceilings.

    Slice one enforces the wall clock and the tool-call cap; the output and
    memory budgets are contract-complete and enforced host-side by the next
    slice (ARBORA-PTE-R004).
    """

    model_config = ConfigDict(extra="forbid")

    timeout_ms: int = Field(default=30_000, ge=100, le=300_000)
    max_tool_calls: int = Field(default=64, ge=1, le=64)
    max_output_chars: int = Field(default=200_000, ge=1_000, le=200_000)
    memory_mb: int = Field(default=128, ge=16, le=128)


class ProgramRunParams(Params):
    """One composed run: program text, the requested tool subset, budgets."""

    program: str = Field(min_length=1, max_length=64_000)
    #: The requested subset, intersected with the admitted set and never
    #: expanding it; each name is ``server/tool`` (ARBORA-PTE-R002).
    tool_names: list[str] = Field(min_length=1, max_length=256)
    budget: ProgramBudget = Field(default_factory=ProgramBudget)


class ToolCallRecord(BaseModel):
    """One privacy-safe record of one in-program call.

    The canonical ToolCall properties -- digests, counts and timing, content
    blanked by the privacy guard -- plus the call's duration. No record ever
    carries program text or argument values (ARBORA-PTE-R003).
    """

    model_config = ConfigDict(extra="forbid")

    trace_schema_version: int
    run_id: str
    tool_name: str
    args: str
    args_digest: str
    args_character_count: int
    result: str
    result_digest: str
    result_character_count: int
    error: str
    error_digest: str
    error_character_count: int
    status: str
    sequence: int
    timestamp: str
    event_sequence: int
    event_cursor: int
    privacy_schema: str
    privacy_redactions: int
    privacy_types: list[str]
    duration_ms: float


class ProgramRunResult(BaseModel):
    """The composed result: value, logs, per-call records, run identifiers."""

    model_config = ConfigDict(extra="forbid")

    result: Any = None
    logs: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    run_id: str
    trace_id: str
    registry_digest: str


def _new_run_id() -> str:
    """Mint the run identity where the work starts (GOC-09)."""
    return "run:" + uuid.uuid4().hex


def _timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _split_tool_name(name: str) -> tuple[str, str] | None:
    parts = name.split("/")
    if len(parts) != 2 or not all(parts):
        return None
    return parts[0], parts[1]


async def _admitted_table(
    context: Any, tool_names: list[str]
) -> dict[str, tuple[str, str]]:
    """Resolve each requested name through the gateway admission at invoke time.

    ARBORA-PTE-R002: the admitted set is the only tool set. A requested name
    outside it refuses ``UNKNOWN_TOOL`` and nothing spawns; a requested subset
    is intersected, never expanded, and program text cannot widen the surface.
    """
    caller = FleetCaller(context)
    table: dict[str, tuple[str, str]] = {}
    for name in tool_names:
        split = _split_tool_name(name)
        if split is None:
            raise OperationRefused("UNKNOWN_TOOL", {"tool": name})
        server, tool = split
        if name in table:
            continue
        try:
            await caller.decision(server, tool, {})
        except OperationRefused as exc:
            raise OperationRefused(
                exc.code, {**dict(exc.details), "tool": name}
            ) from exc
        except PermissionError as exc:
            raise OperationRefused(
                _admission_code(exc), {"server": server, "tool": name}
            ) from exc
        table[name] = (server, tool)
    return table


def _admission_code(exc: PermissionError) -> str:
    """An unadmitted item is ``UNKNOWN_TOOL``; an authority denial stays denied.

    The gateway names its not-admitted case with its own refusal text; this is
    the one place that text is read (ARBORA-PTE-R002).
    """
    return "UNKNOWN_TOOL" if "not admitted" in str(exc) else "POLICY_DENIED"


def _capacity_guard(context: Any) -> Any:
    """The partition limiter as ``fleet.call`` binds it; unbound means unguarded."""
    from arbora.api.domain.fleet.throttle_service import UNGUARDED, CapacityGuard

    limiter = context.services.get("partition_limiter")
    recorder = context.services.get("outcome_recorder")
    if limiter is None or recorder is None:
        return UNGUARDED
    return CapacityGuard(
        limiter, recorder, lambda t: OperationRefused(t.code, t.details)
    )


def _capacity_partition(context: Any, server: str, effect: Effect) -> Any:
    """Tenant, child, read or write class and policy revision of one call."""
    from arbora.api.domain.fleet.error_budget import Partition

    return Partition(
        tenant=str(context.caller.tenant),
        child=str(server),
        operation_class="read" if effect == Effect.READ else "write",
        policy_revision=str(context.caller.policy_revision),
    )


def _record(
    run_id: str,
    name: str,
    arguments: Mapping[str, Any],
    result: Any,
    error: Any,
    sequence: int,
    started: float,
    *,
    status: str,
) -> dict[str, Any]:
    """One canonical privacy-safe record under the run's trace (ARBORA-PTE-R003)."""
    props = tool_call_properties(
        run_id=run_id,
        tool_name=name,
        args=arguments,
        result=result,
        error=error,
        status=status,
        sequence=sequence,
        timestamp=_timestamp(),
        event_sequence=sequence,
    )
    return {**props, "duration_ms": (time.monotonic() - started) * 1000}


def _refusal(code: str, detail: Mapping[str, Any]) -> dict[str, Any]:
    return {"ok": False, "code": code, "detail": dict(detail)}


async def _governed_call(
    context: Any,
    run_id: str,
    name: str,
    server: str,
    tool: str,
    arguments: dict[str, Any],
    sequence: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """One in-program call under the direct-call rules (ARBORA-PTE-R003/R005).

    The decision rechecks item authority at call time through the gateway --
    the identical path ``fleet.call`` takes. A destructive effect refuses here
    by item name with no effect; a write effect lands under the capacity
    partition. Either way one record leaves with the response.
    """
    caller = FleetCaller(context)
    started = time.monotonic()
    try:
        decision = await caller.decision(server, tool, arguments)
    except OperationRefused as exc:
        return _refusal(exc.code, exc.details), _record(
            run_id, name, arguments, None, exc.code, sequence, started, status="error"
        )
    except PermissionError:
        return _refusal("POLICY_DENIED", {"server": server, "tool": tool}), _record(
            run_id,
            name,
            arguments,
            None,
            "POLICY_DENIED",
            sequence,
            started,
            status="error",
        )
    if decision.effect is Effect.DESTRUCTIVE:
        detail = {
            "server": server,
            "tool": tool,
            "reason": "destructive items are refused inside composed programs",
        }
        return _refusal("POLICY_DENIED", detail), _record(
            run_id,
            name,
            arguments,
            None,
            "POLICY_DENIED",
            sequence,
            started,
            status="error",
        )

    async def forward() -> Any:
        return await caller.call(server, tool, arguments)

    try:
        value = await _capacity_guard(context).run(
            lambda: _capacity_partition(context, server, decision.effect), forward
        )
    except OperationRefused as exc:
        return _refusal(exc.code, exc.details), _record(
            run_id, name, arguments, None, exc.code, sequence, started, status="error"
        )
    except PermissionError:
        return _refusal("POLICY_DENIED", {"server": server, "tool": tool}), _record(
            run_id,
            name,
            arguments,
            None,
            "POLICY_DENIED",
            sequence,
            started,
            status="error",
        )
    return {"ok": True, "result": value}, _record(
        run_id, name, arguments, value, None, sequence, started, status="ok"
    )


def _on_call(
    context: Any,
    run_id: str,
    admitted: Mapping[str, tuple[str, str]],
    records: list[dict[str, Any]],
) -> Any:
    """The bridge callback: govern one call, record it, answer the worker."""

    async def on_call(name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        server, tool = admitted[name]
        response, record = await _governed_call(
            context, run_id, name, server, tool, dict(arguments), len(records) + 1
        )
        records.append(record)
        return response

    return on_call


def _error_code(outcome: WorkerOutcome) -> str:
    """The closed code a terminal worker error maps to (ARBORA-PTE-R004)."""
    if outcome.error_type == "ToolCallCapExceeded":
        return "RESOURCE_LIMIT"
    # A program's own failure is caller-side: the details carry its type.
    return "INVALID_ARGUMENT"


async def _audit_run(
    context: Any,
    op: OpSpec,
    params: Mapping[str, Any],
    run_id: str,
    trace: str,
    *,
    failed: bool,
) -> None:
    """The run-level audit event: identifiers only, never program text (R003)."""
    services = context.operation_services
    if services is None:
        return
    from arbora.api.invoke.audit import run_audit_event

    event = run_audit_event(
        {"run_id": run_id, "trace_id": trace, "status": "failed" if failed else "ok"},
        context.caller,
        op=op,
        params=params,
        result_status="failed" if failed else "ok",
        surface=getattr(context, "surface", ""),
    )
    caller = context.caller
    if event.get("surface"):
        from arbora.api.invoke.audit import run_event_caller

        caller = run_event_caller(caller)
        event["audit_ref"] = await services.audit_preflight(
            event, AuditClass.EVENT, caller
        )
    await services.audit_write(event, AuditClass.EVENT, caller)


async def handle_execution_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Refuse before spawn, govern every call, settle and reap every run."""
    run_id = _new_run_id()
    trace = trace_id(run_id)
    admitted = await _admitted_table(context, params["tool_names"])
    budget = params["budget"]
    records: list[dict[str, Any]] = []
    try:
        outcome = await WorkerSupervisor().run(
            program=params["program"],
            tool_names=tuple(admitted),
            max_tool_calls=budget["max_tool_calls"],
            timeout_ms=budget["timeout_ms"],
            on_call=_on_call(context, run_id, admitted, records),
        )
    except WorkerTimeout as exc:
        await _audit_run(context, op, params, run_id, trace, failed=True)
        raise OperationRefused(
            "TIMEOUT",
            {
                "timeout_ms": exc.timeout_ms,
                "worker_reaped": True,
                "run_id": run_id,
                "trace_id": trace,
            },
        ) from exc
    except WorkerUnavailable as exc:
        await _audit_run(context, op, params, run_id, trace, failed=True)
        raise OperationRefused(
            "UNAVAILABLE", {"reason": exc.reason, "run_id": run_id, "trace_id": trace}
        ) from exc
    except WorkerCrashed as exc:
        await _audit_run(context, op, params, run_id, trace, failed=True)
        raise OperationRefused(
            "INTERNAL",
            {
                "reason": exc.reason,
                "returncode": exc.returncode,
                "run_id": run_id,
                "trace_id": trace,
            },
        ) from exc
    await _audit_run(
        context, op, params, run_id, trace, failed=outcome.status == "error"
    )
    if outcome.status == "error":
        field = "result" if outcome.error_type == "ResultNotSerializable" else "program"
        raise OperationRefused(
            _error_code(outcome),
            {
                "field": field,
                "error_type": outcome.error_type,
                "message": outcome.message,
                "run_id": run_id,
                "trace_id": trace,
            },
        )
    return {
        "value": {
            "result": outcome.result,
            "logs": list(outcome.logs),
            "tool_calls": records,
            "run_id": run_id,
            "trace_id": trace,
            "registry_digest": context.registry_digest,
        }
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="execution.run",
            verb=Verb.ACT,
            summary="Run caller program text over exactly the caller's admitted tools",
            examples=("compose two admitted read tools in one program",),
            params=ProgramRunParams,
            result=ProgramRunResult,
            binding=Composite(
                handler="arbora.api.ops.composed_execution.handle_execution_run"
            ),
            scopes=frozenset({"mcp:delegate"}),
            http=HttpShape(method="POST", path="/api/v1/execution/run"),
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
    )


specs = operations


__all__ = [
    "ProgramBudget",
    "ProgramRunParams",
    "ProgramRunResult",
    "ToolCallRecord",
    "handle_execution_run",
    "operations",
    "specs",
]
