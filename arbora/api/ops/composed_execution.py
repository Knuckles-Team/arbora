"""Composed execution: one operation runs caller program text over the tools
the caller is admitted to.

ARBORA-PTE-R001 to R006 (slice one). The operation declares ``execution.run``
(verb ``act``, effect write, audit event, scope ``mcp:delegate``, HTTP
``POST /api/v1/execution/run``) and rides the one invoke pipeline like every
other served operation: validation, authorization, the op-level audit event
and the effect journal's replay ownership are the pipeline's.

The handler computes the admitted tool set at invoke time -- each requested
name is resolved through the fleet gateway's admission, the same projection
the catalog operations use (ARBORA-PTE-R002). Arbora runs no program text: it
hands the program to the harness code step, whose disposable sandbox runs it
(ARBORA-PTE-R006). The script reaches arbora only through the run door with a
run-scoped credential minted on behalf of the caller (ARBORA-PTE-R007), and
every call it makes is dispatched as ``fleet.call`` through the one invoke
pipeline -- the same gateway decision, confirmation, principal rule, capacity
partition and audit event a direct call meets -- with one privacy-safe record
per call (ARBORA-PTE-R003).
Destructive-effect items refuse inside programs by item name. Writes take one
run-level preview: a dry run records the exact writes and performs none, one
confirmed plan approves that list, and the confirmed run refuses any write not
on it (ARBORA-PTE-R005). A program cannot manufacture a confirmation: the door
carries a tool name and arguments, never an approval reference.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections import Counter
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.pipeline_authority import issue_bound_plan
from arbora.api.ops._common import FleetCaller, Params
from arbora.api.ops.nested_invoke import invoke_registered
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    FreeInRun,
    HttpShape,
    Idempotency,
    OpSpec,
    Verb,
)
from arbora.core.claims import params_digest
from arbora.core.socket_folder import SocketFolderTooLong
from arbora.execution.program_envelope import (
    ProgramEnvelope,
    read_envelope,
    script_for,
)
from arbora.execution.run_door import RunDoor
from arbora.observability.trace_ontology import tool_call_properties, trace_id


class ProgramBudget(BaseModel):
    """The run's budgets; a caller may lower, never raise, the host ceilings.

    The wall clock and the memory limit become the code step sandbox's limits;
    the run door counts calls; output above the cap fails the run
    (ARBORA-PTE-R004).
    """

    model_config = ConfigDict(extra="forbid")

    timeout_ms: int = Field(
        default=30_000,
        ge=100,
        le=300_000,
        description="How long the program may run. The start of its sandbox counts too, "
        "so on a busy host a limit below a few seconds can end before the first call.",
    )
    max_tool_calls: int = Field(default=64, ge=1, le=64)
    max_output_chars: int = Field(default=200_000, ge=1_000, le=200_000)
    memory_mb: int = Field(default=128, ge=16, le=128)


class ApprovedWrite(BaseModel):
    """One write a dry run recorded: the item and its argument digest (R005)."""

    model_config = ConfigDict(extra="forbid")

    server: str = Field(min_length=1, max_length=256)
    tool: str = Field(min_length=1, max_length=256)
    args_digest: str = Field(min_length=1, max_length=128)


class ProgramRunParams(Params):
    """One composed run: program text, the requested tool subset, budgets."""

    program: str = Field(min_length=1, max_length=64_000)
    #: The requested subset, intersected with the admitted set and never
    #: expanding it; each name is ``server/tool`` (ARBORA-PTE-R002).
    tool_names: list[str] = Field(min_length=1, max_length=256)
    budget: ProgramBudget = Field(default_factory=ProgramBudget)
    #: Absent: the run is the dry run. Present and non-empty: the confirmed
    #: run, plan-gated by the pipeline, performing only these writes (R005).
    approved_writes: list[ApprovedWrite] | None = Field(default=None, max_length=64)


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


class _WriteGate:
    """The run's write rule: a dry run records, a confirmed run checks (R005)."""

    def __init__(self, approved: list[Mapping[str, Any]] | None) -> None:
        self.dry = approved is None
        self._remaining = Counter(
            (item["server"], item["tool"], item["args_digest"])
            for item in approved or ()
        )
        self.recorded: list[dict[str, str]] = []

    def verdict(self, server: str, tool: str, arguments: Mapping[str, Any]) -> str:
        """``record`` in a dry run; ``run`` for an approved write; else ``deny``."""
        digest = params_digest(arguments)
        if self.dry:
            self.recorded.append(
                {"server": server, "tool": tool, "args_digest": digest}
            )
            return "record"
        key = (server, tool, digest)
        if self._remaining[key] <= 0:
            return "deny"
        self._remaining[key] -= 1
        return "run"


def _short_answer(
    effect: Effect,
    writes: _WriteGate,
    item: tuple[str, str],
    arguments: Mapping[str, Any],
) -> tuple[dict[str, Any], Any, str] | None:
    """The answer a call gets without reaching the chokepoint, or ``None`` (R005).

    A read goes on. A destructive item refuses by name and is never recorded.
    Any other effect is a write: a dry run records it and answers without
    performing it, and a confirmed run lets it go on only if it is on the
    approved list.
    """
    server, tool = item
    if effect is Effect.READ:
        return None
    if effect is Effect.DESTRUCTIVE:
        reason = "destructive items are refused inside composed programs"
    else:
        verdict = writes.verdict(server, tool, arguments)
        if verdict == "record":
            return {"ok": True, "result": None, "dry_run": True}, None, "dry_run"
        if verdict == "run":
            return None
        reason = "the write is not on the approved preview list"
    detail = {"server": server, "tool": tool, "reason": reason}
    return _refusal("POLICY_DENIED", detail), "POLICY_DENIED", "error"


async def _governed_call(
    context: Any,
    run_id: str,
    item: tuple[str, str, str],
    arguments: dict[str, Any],
    sequence: int,
    writes: _WriteGate,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """One in-program call through the ``fleet.call`` chokepoint (R003/R005).

    The call is dispatched as ``fleet.call`` through the one invoke pipeline,
    as the caller, so every rule a direct call meets applies unchanged: the
    item's resolved effect, its confirmation (a plan or console step-up a
    program cannot give, so it refuses), its principal rule, the executor
    scopes, the capacity partition and the per-call audit event. Before that,
    a destructive item refuses by item name, a dry run records a write and
    performs nothing, and a confirmed run refuses a write not on its approved
    list (R005). Either way one privacy-safe record leaves with the response.
    """
    name, server, tool = item
    started = time.monotonic()

    def answered(response: dict[str, Any], result: Any, error: Any, status: str) -> Any:
        record = _record(
            run_id, name, arguments, result, error, sequence, started, status=status
        )
        return response, record

    try:
        decision = await FleetCaller(context).decision(server, tool, arguments)
        short = _short_answer(decision.effect, writes, (server, tool), arguments)
        if short is not None:
            response, error, status = short
            return answered(response, None, error, status)
        answer = await invoke_registered(
            context,
            "fleet.call",
            {"server": server, "tool": tool, "arguments": arguments},
            key_suffix=str(sequence),
        )
    except OperationRefused as exc:
        return answered(_refusal(exc.code, exc.details), None, exc.code, "error")
    except PermissionError:
        detail = {"server": server, "tool": tool}
        return answered(
            _refusal("POLICY_DENIED", detail), None, "POLICY_DENIED", "error"
        )
    value = answer.get("value") if isinstance(answer, Mapping) else answer
    return answered({"ok": True, "result": value}, value, None, "ok")


async def _admitted_call(
    context: Any,
    run_id: str,
    admitted: Mapping[str, tuple[str, str]],
    records: list[dict[str, Any]],
    writes: _WriteGate,
    name: str,
    arguments: dict[str, Any],
) -> Mapping[str, Any]:
    """Refuse a name outside the admitted set; otherwise govern and record it."""
    if name not in admitted:
        return _refusal("UNKNOWN_TOOL", {"tool": name})
    server, tool = admitted[name]
    response, record = await _governed_call(
        context, run_id, (name, server, tool), arguments, len(records) + 1, writes
    )
    records.append(record)
    return response


def _on_call(
    context: Any,
    run_id: str,
    admitted: Mapping[str, tuple[str, str]],
    records: list[dict[str, Any]],
    writes: _WriteGate,
) -> Any:
    """The run door's gate: admit a name, govern one call, record it."""

    async def on_call(name: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        return await _admitted_call(
            context, run_id, admitted, records, writes, name, dict(arguments)
        )

    return on_call


def _found_tool(row: Mapping[str, Any], admitted: Mapping[str, Any]) -> dict[str, Any]:
    name = f"{row.get('server')}/{row.get('name')}"
    return {
        "tool": name,
        "description": str(row.get("description") or ""),
        "callable": name in admitted,
    }


def _on_find(context: Any, admitted: Mapping[str, tuple[str, str]]) -> Any:
    """The run door's find: ``fleet.catalog.search`` as the caller (R009).

    The search runs through the one invoke pipeline under the caller's own
    discovery scope, so it sees exactly the catalog the caller could find
    directly. A match outside the run's tools is reported as not callable;
    finding a tool never widens the run (R002).
    """
    searches = 0

    async def on_find(query: str, limit: int) -> Mapping[str, Any]:
        nonlocal searches
        searches += 1
        try:
            answer = await invoke_registered(
                context,
                "fleet.catalog.search",
                {"query": query, "kinds": ["tool"], "limit": limit},
                key_suffix=f"find-{searches}",
            )
        except OperationRefused as exc:
            return _refusal(exc.code, exc.details)
        except PermissionError:
            return _refusal("POLICY_DENIED", {"operation": "fleet.catalog.search"})
        value = answer.get("value") if isinstance(answer, Mapping) else answer
        rows = value.get("items", []) if isinstance(value, Mapping) else []
        found = [
            _found_tool(row, admitted)
            for row in rows
            if isinstance(row, Mapping) and row.get("kind", "tool") == "tool"
        ]
        return {"ok": True, "result": found}

    return on_find


def _error_code(envelope: ProgramEnvelope) -> str:
    """The closed code a program's own failure maps to (ARBORA-PTE-R004)."""
    if envelope.error_type == "ToolCallCapExceeded":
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


#: The sandbox's task cap for one program: the interpreter and a few threads.
_PROCESS_COUNT = 4
#: How long disposal waits after terminating the group before it kills it.
_GRACE_MS = 200
#: The code step's launch bound: the run credential's absolute cap is this
#: plus the run's wall time from issuance (ARBORA-PTE-R007).
_LAUNCH_MS = 5_000


def plan_gated_op(op: OpSpec, params: Mapping[str, Any]) -> OpSpec:
    """A run carrying an approved write list runs only by consuming a plan (R005)."""
    if params.get("approved_writes"):
        return op.model_copy(update={"confirm": Confirm.PLAN})
    return op


def _code_step() -> tuple[Any, Any]:
    """The harness code step and its sandbox module, or ``UNAVAILABLE`` (R006)."""
    try:
        from meristem.harness.plan_runtime import run_code_step
        from meristem.runtime import program_sandbox
    except ImportError as exc:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "harness code step unavailable"}
        ) from exc
    return run_code_step, program_sandbox


#: A path of the host, and a text long enough to be a credential.
_HOST_PATH = re.compile(r"(?<![\w])[~/][^\s'\":,)]*")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-+=.]{24,}")
_DETAIL_MAX = 200


def _sandbox_detail(detail: Any) -> dict[str, str]:
    """The sandbox's own reason in one bounded line, without a host path or a token."""
    text = " ".join(str(detail or "").split())
    text = _LONG_TOKEN.sub("<hidden>", _HOST_PATH.sub("<path>", text))
    printable = "".join(char for char in text if char.isprintable())
    return {"sandbox_detail": printable[:_DETAIL_MAX]} if printable else {}


def _sandbox_refusal(exc: Any) -> OperationRefused:
    """A sandbox refusal before any program text runs (R006)."""
    if exc.code == "SANDBOX_CAPABILITY_MISSING":
        return OperationRefused(
            "UNAVAILABLE",
            {
                "reason": "sandbox capability missing",
                "layers": list(exc.layers),
                **_sandbox_detail(getattr(exc, "detail", "")),
            },
        )
    return OperationRefused("INTERNAL", {"reason": exc.code})


logger = logging.getLogger(__name__)

#: What the caller of a program reads; the log names the folder.
_TOO_LONG = MappingProxyType(
    {
        "reason": "the temporary folder path is too long",
        "next_step": "Set TMPDIR to a folder with a shorter path and restart arbora.",
    }
)


async def _opened(door: RunDoor) -> dict[str, str]:
    """Open the door; the operator reads which folder is too long, the caller why."""
    try:
        return await door.open()
    except SocketFolderTooLong as refused:
        logger.error("no program can run: %s", refused)
        raise OperationRefused("UNAVAILABLE", _TOO_LONG) from None


def _step_envelope(result: Any, budget: Mapping[str, Any]) -> ProgramEnvelope:
    """Read a completed step, or refuse how it ended (R004)."""
    if result.status == "completed":
        return read_envelope(result.value)
    if result.code == "CODE_STEP_RETURN_TOO_LARGE":
        raise OperationRefused(
            "RESOURCE_LIMIT",
            {"field": "output", "max_output_chars": budget["max_output_chars"]},
        )
    if result.code == "wall_time_exceeded":
        raise OperationRefused(
            "TIMEOUT", {"timeout_ms": budget["timeout_ms"], "sandbox_disposed": True}
        )
    if result.code == "memory_exceeded":
        raise OperationRefused(
            "RESOURCE_LIMIT", {"field": "memory_mb", "memory_mb": budget["memory_mb"]}
        )
    raise OperationRefused(
        "INTERNAL",
        {"reason": "the program script ended", "exit_code": result.exit_code},
    )


async def _run_in_code_step(
    program: str,
    tool_names: tuple[str, ...],
    budget: Mapping[str, Any],
    gate: Any,
    finder: Any,
) -> ProgramEnvelope:
    """Open the run door, hand the script to the code step, close the door (R006/R007).

    The door closes -- revoking the run credential -- on every path, after the
    code step has disposed of its sandbox.
    """
    run_code_step, program_sandbox = _code_step()
    door = RunDoor(
        gate,
        finder=finder,
        wall_time_ms=budget["timeout_ms"],
        launch_ms=_LAUNCH_MS,
        max_calls=budget["max_tool_calls"],
    )
    environment = await _opened(door)
    try:
        sandbox = program_sandbox.ProgramSandbox(
            program_sandbox.SandboxLimits(
                memory_bytes=budget["memory_mb"] * 1024 * 1024,
                wall_time_ms=budget["timeout_ms"],
                process_count=_PROCESS_COUNT,
                grace_ms=_GRACE_MS,
            ),
            runtime_paths=program_sandbox.python_runtime_paths(),
            door_socket=door.socket_path,
            env=environment,
            probe=program_sandbox.probe_layers,
        )
        try:
            result = await run_code_step(
                {"mode": "code", "script": script_for(program, tool_names)},
                sandbox,
                return_max_bytes=budget["max_output_chars"],
            )
        except program_sandbox.SandboxRefusal as exc:
            raise _sandbox_refusal(exc) from exc
    finally:
        await door.close()
    return _step_envelope(result, budget)


async def _write_preview(
    context: Any,
    op: OpSpec,
    params: Mapping[str, Any],
    recorded: list[dict[str, str]],
    identity: Mapping[str, str],
) -> OperationRefused:
    """Issue one plan over the run plus its exact write list (R005)."""
    services = context.operation_services
    if services is None:
        return OperationRefused("UNAVAILABLE", {"reason": "plan store unavailable"})
    confirm = {**params, "approved_writes": recorded}
    issued = await issue_bound_plan(
        plan_gated_op(op, confirm), confirm, context.caller, services
    )
    details = {**dict(issued.details or {}), "writes": recorded, **identity}
    if issued.code == "CONFIRMATION_REQUIRED":
        details["params"] = confirm
    return OperationRefused(issued.code, details)


async def handle_execution_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Refuse before any program runs, govern every call, dispose every run."""
    run_id = _new_run_id()
    trace = trace_id(run_id)
    identity = {"run_id": run_id, "trace_id": trace}
    admitted = await _admitted_table(context, params["tool_names"])
    budget = params["budget"]
    writes = _WriteGate(params.get("approved_writes"))
    records: list[dict[str, Any]] = []
    gate = _on_call(context, run_id, admitted, records, writes)
    try:
        envelope = await _run_in_code_step(
            params["program"],
            tuple(admitted),
            budget,
            gate,
            _on_find(context, admitted),
        )
    except OperationRefused as exc:
        await _audit_run(context, op, params, run_id, trace, failed=True)
        raise OperationRefused(exc.code, {**dict(exc.details), **identity}) from exc
    failed = envelope.status == "error"
    await _audit_run(context, op, params, run_id, trace, failed=failed)
    if writes.recorded:
        raise await _write_preview(context, op, params, writes.recorded, identity)
    if failed:
        field = (
            "result" if envelope.error_type == "ResultNotSerializable" else "program"
        )
        raise OperationRefused(
            _error_code(envelope),
            {
                "field": field,
                "error_type": envelope.error_type,
                "message": envelope.message,
                **identity,
            },
        )
    return {
        "value": {
            "result": envelope.result,
            "logs": list(envelope.logs),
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
            free_in_run=FreeInRun.READS_ONLY,
        ),
    )


specs = operations


__all__ = [
    "ApprovedWrite",
    "ProgramBudget",
    "ProgramRunParams",
    "ProgramRunResult",
    "ToolCallRecord",
    "handle_execution_run",
    "operations",
    "plan_gated_op",
    "specs",
]
