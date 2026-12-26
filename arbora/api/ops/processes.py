"""Process operations: plan from the engine and run the sealed plan (ARBORA-OPS-R898).

``process.plan`` asks the engine ``Decide`` ``ProcessPlan`` question over one stored
workflow version and returns the sealed plan, its digest and the bindings unchanged:
arbora adds no binding and no ranking. An approval step is an ordinary item of the inbox:
``approvals.list`` shows it and ``approvals.decide`` decides it. ``process.run`` plans, resolves the
bound prompts, binds the decision port and the approval waiter, and runs the sealed plan
through the meristem run loop (MERISTEM-RUN-R018, ARBORA-OPS-R898.5). Against a pinned
meristem without the control step kinds and ports it refuses ``UNAVAILABLE`` naming them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.domain.processes.journal import RunJournal, RunKey
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.bootstrap import caller_dispatch_graph
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, _build_op, build_read_op
from arbora.api.ops.approval_host import approvals_of
from arbora.api.ops.approval_ports import ProcessKeyValues
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.ops.policy import policy_guard
from arbora.api.ops.run_steps import require_earlier_result, require_result
from arbora.api.ops.tools_in_answers import require_seen_tools, tools_of
from arbora.api.registry import (
    AuditClass,
    Effect,
    Idempotency,
    OpSpec,
    Verb,
)
from arbora.core.run_end import RunEnd
from arbora.security.proposer import UNKNOWN, proposer_of

READ_SCOPE = "process:read"
RUN_SCOPE = "process:run"
#: The replay owner of ``process.run``: the run id derives from the verified tenant and the
#: idempotency key, and the engine journal admits one run entry per run id.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"process.run": "process.journal:run-by-key"}
)
QUESTION_ID = "arbora.process.plan"
_ID = Field(min_length=1, max_length=256)


class ProcessPlanParams(Params):
    workflow_id: str = _ID
    version: int = Field(ge=0)


class ProcessPlanResult(Params):
    plan: dict[str, Any]
    plan_digest: str
    bindings: list[Any]
    decision_id: str


class ProcessRunParams(Params):
    workflow_id: str = _ID
    version: int = Field(ge=0)
    inputs: dict[str, Any] = Field(default_factory=dict)


class ProcessRunResult(Params):
    run_id: str
    plan_digest: str
    status: str
    #: A run without a result is refused, so this is the end of a completed one.
    end_reason: str
    output: Any = None
    error: Any = None
    tasks: dict[str, Any] = Field(default_factory=dict)


def _tenant(context: Any) -> str:
    return str(context.caller.tenant)


async def journal_for(context: Any) -> RunJournal:
    """The run journal in the process identity's own key space of the caller's tenant."""
    values = ProcessKeyValues(
        context.operation_services.runtime,
        await caller_dispatch_graph(context),
        _tenant(context),
    )
    return RunJournal(values.send)


async def handle_process_plan(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The engine's sealed plan of one workflow version, its digest and its bindings."""
    from medulla.decision_client import process_plan_request

    from arbora.api.domain.deployment.placement import (
        check_receipt,
        decide_params,
        single_record,
    )
    from arbora.api.ops.plans import _feature_schema

    request = process_plan_request(
        _tenant(context),
        QUESTION_ID,
        await _feature_schema(context, _tenant(context)),
        graph=await caller_dispatch_graph(context),
        workflow_id=params["workflow_id"],
        version=params["version"],
        **await tools_of(context),
    )
    with policy_guard():
        answered = await engine_send(context, "Decide", decide_params(request))
    record = single_record(answered)
    check_receipt(record, request, str(context.caller.principal))
    answer = record.get("answer")
    plan = answer.get("value") if isinstance(answer, Mapping) else None
    if not isinstance(plan, Mapping) or not plan.get("plan_digest"):
        raise unavailable("engine result malformed")
    premises = record.get("premises") or ()
    await require_seen_tools(context, [plan, premises])
    return {
        "plan": dict(plan),
        "plan_digest": str(plan["plan_digest"]),
        "bindings": [p for p in premises if _is_binding(p)],
        "decision_id": str(record.get("record_id", "")),
    }


def _is_binding(premise: Any) -> bool:
    name = premise.get("id") if isinstance(premise, Mapping) else premise
    return isinstance(name, str) and name.startswith("binding:")


def _run_key(context: Any) -> RunKey:
    """The run of one request: stable per tenant, starter and idempotency key."""
    caller = context.caller
    proposer, kind = proposer_of(caller.session)
    return RunKey.of(
        _tenant(context),
        str(caller.principal),
        str(context.idempotency_key),
        kind if proposer == caller.principal else UNKNOWN,
    )


def _prompt_reader(context: Any) -> Any:
    """``prompt IRI -> text`` read through the engine as the verified caller."""
    from arbora.api.domain.agent_host.port_services import BODY_PROPERTIES

    async def read(iri: str) -> str | None:
        try:
            answer = await engine_send(context, "GetNodeProperties", {"node_id": iri})
        except EngineRefusal:
            return None
        found = answer.get("properties", answer) if isinstance(answer, Mapping) else {}
        for name in BODY_PROPERTIES:
            value = found.get(name) if isinstance(found, Mapping) else None
            if isinstance(value, str) and value:
                return value
        return None

    return read


def _decide_call(context: Any) -> Any:
    """The ``RunCall`` of the control-step ``Decide``: the engine answer, checked and wrapped."""
    from arbora.api.domain.deployment.placement import (
        check_receipt,
        decide_params,
        single_record,
    )

    async def call(
        op_id: str, params: Mapping[str, Any], run_ref: str, plan_ref: str | None = None
    ) -> dict[str, Any]:
        try:
            batch = await engine_send(
                context, "Decide", decide_params(params["request"])
            )
            record = single_record(batch)
            check_receipt(record, params["request"], str(context.caller.principal))
        except EngineRefusal as refused:
            return {"outcome": "refused", "refusal_code": refused.code}
        return {"outcome": "answered", "payload": {"records": [record]}}

    return call


def _run_ports(
    context: Any, evidence: Any, graph: str, run: RunKey, plan_digest: str
) -> Any:
    from arbora.api.domain.processes.run_ports import process_host_ports

    wait = context.services.get("process_wait") or asyncio.sleep
    schema = context.services.get("process_question_schema")
    return process_host_ports(
        call=_decide_call(context),
        tenant=_tenant(context),
        graph=graph,
        schema_of=schema if callable(schema) else _published_schema(context),
        items=approvals_of(context),
        run=run,
        plan_digest=plan_digest,
        wait=wait,
        evidence=evidence,
    )


def _published_schema(context: Any) -> Any:
    """``(tenant, question id) -> the pin published for it`` (ARBORA-OPS-R898.5), read-only."""
    from arbora.api.task_plan_schema import rank_pin

    def of(tenant: str, question_id: str) -> Mapping[str, Any] | None:
        return rank_pin(
            context.services.get("catalog_rank_schema_pins"), tenant, question_id
        )

    return of


async def _begin_run(
    journal: RunJournal,
    run: RunKey,
    planned: Mapping[str, Any],
    params: Mapping[str, Any],
) -> None:
    """Journal the run once; a replay of the same key never starts a second run."""
    evidence = await journal.evidence(run)
    if evidence["run"] is not None:
        done = evidence["settled"]
        raise _Replayed(run.run_id, str(planned["plan_digest"]), done)
    names = (b.get("id") if isinstance(b, Mapping) else b for b in planned["bindings"])
    sources = {str(n).removeprefix("binding:"): "engine" for n in names}
    await journal.begin(
        run,
        plan_digest=str(planned["plan_digest"]),
        workflow_id=params["workflow_id"],
        version=params["version"],
        binding_sources=sources,
    )


class _Replayed(Exception):
    """The key already started this run; ``settled`` is its settled entry, or ``None``."""

    def __init__(
        self, run_id: str, digest: str, settled: Mapping[str, Any] | None
    ) -> None:
        super().__init__(run_id)
        self.run_id, self.digest, self.settled = run_id, digest, settled


async def _replay(context: Any, replay: _Replayed) -> dict[str, Any]:
    """The end of the earlier run, as it was recorded; it is not run again."""
    if replay.settled is None:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "this process run already started"}
        ) from None
    end = str(replay.settled.get("end_reason", RunEnd.END_UNKNOWN))
    await require_earlier_result(context, replay.run_id, end)
    return {
        "run_id": replay.run_id,
        "end_reason": end,
        "plan_digest": replay.digest,
        "status": str(replay.settled["status"]),
        "tasks": {},
    }


async def handle_process_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Plan, bind the ports and run one stored workflow as one governed agent DAG."""
    from arbora.api.domain.processes.run_plan import (
        ProcessPromptUnresolved,
        resolve_prompts,
    )
    from arbora.api.domain.processes.run_ports import RunEvidence
    from arbora.api.ops.plan_execution import execute_task_plan
    from arbora.api.ops.plan_fleet_steps import fleet_step_tools
    from arbora.api.ops.plans import _plan_model
    from arbora.security.run_rights import run_session

    planned = await handle_process_plan(context, params, op)
    plan = planned["plan"]
    try:
        prompts = await resolve_prompts(_prompt_reader(context), plan)
    except ProcessPromptUnresolved as unresolved:
        raise OperationRefused(
            "PROCESS_PROMPT_UNRESOLVED", {"task_id": unresolved.task_id}
        ) from None
    evidence, key = RunEvidence(), _run_key(context)
    graph = await caller_dispatch_graph(context)
    ports = _run_ports(context, evidence, graph, key, str(planned["plan_digest"]))
    journal = await journal_for(context)
    try:
        await _begin_run(journal, key, planned, params)
    except _Replayed as replay:
        return await _replay(context, replay)
    # A run decides no approval.
    with run_session(context.caller.session):
        run = await execute_task_plan(
            plan,
            _plan_model(context),
            run_id=key.run_id,
            fleet=fleet_step_tools(context, plan),
            config=context.services["config"],
            ports=ports,
            prompts=prompts,
        )
    status = str(run.get("status") or "failed")
    await journal.settle(
        key,
        status=status,
        end_reason=run["end_reason"],
        branch_verdicts=evidence.branch_verdicts,
        decision_records=evidence.decision_records,
        approvals=evidence.approvals,
    )
    await require_result(context, {**run, "run_id": key.run_id})
    return {
        "run_id": key.run_id,
        "plan_digest": planned["plan_digest"],
        "status": status,
        "end_reason": run["end_reason"],
        "output": run.get("output"),
        "error": run.get("error"),
        "tasks": run.get("tasks") or {},
    }


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.processes"
    return (
        build_read_op(
            op_id="process.plan",
            summary="Read the engine's sealed plan, digest and bindings of one workflow version",
            examples=("plan this process workflow",),
            params=ProcessPlanParams,
            result=ProcessPlanResult,
            handler=f"{module}.handle_process_plan",
            scope=READ_SCOPE,
        ),
        _build_op(
            op_id="process.run",
            summary="Run one stored process workflow as a governed agent run",
            examples=("run this process workflow",),
            params=ProcessRunParams,
            result=ProcessRunResult,
            handler=f"{module}.handle_process_run",
            scope=RUN_SCOPE,
            verb=Verb.ACT,
            effect=Effect.WRITE,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "RUN_SCOPE",
    "READ_SCOPE",
    "handle_process_plan",
    "handle_process_run",
    "journal_for",
    "operations",
    "specs",
]
