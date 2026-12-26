"""Process plan and run operations (ARBORA-OPS-R898.1, R898.2, R898.5)."""

from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import plan_execution as _plan_execution
from arbora.api.ops import processes
from arbora.api.ops.approvals import handle_approvals_decide
from arbora.api.registry import Idempotency
from arbora.security.session import current_session
from tests.api._engine_double import context
from tests.api.approval_support import EngineLeases, approval_check, person_context
from tests.pin_lag.test_host_ports_pin_lag import main_shape  # noqa: F401
from tests.processes._support import main_run_task, no_gate  # noqa: F401
from tests.question_kinds import declare_question_kinds
from tests.security._signed_in import DECIDING, approver

PRINCIPAL = "principal:one"
_OPS = {op.id: op for op in processes.operations()}


@pytest.mark.spec("ARBORA-OPS-R898.1")
def test_models_round_trip_engine_vectors() -> None:
    plan = processes.ProcessPlanParams(workflow_id="wf", version=3)
    run = processes.ProcessRunParams(workflow_id="wf", version=3, inputs={"a": 1})
    for model in (plan, run):
        assert type(model).model_validate(model.model_dump()) == model
    with pytest.raises(ValidationError):
        processes.ProcessPlanParams(workflow_id="wf", version=1, extra=1)  # type: ignore[call-arg]


def _structural_request(
    tenant: str,
    question_id: str,
    schema: Any,
    *,
    graph: str,
    workflow_id: str,
    version: int,
    servers: list[str],
    tools: list[str],
) -> dict[str, Any]:
    # The engine learns what this person may use, and nothing more.
    assert (servers, tools) == ([], ["srv/fetch"])
    from medulla.decision_client import DeclaredOption, decide_request, declared, param

    return decide_request(
        tenant,
        (question_id, "process_plan", "ordinary"),
        declared([DeclaredOption("process_plan")]),
        schema,
        params=[
            param("graph", "text", graph),
            param("process_plan", "text", f"{workflow_id}:{version}"),
        ],
    )


@pytest.mark.spec("ARBORA-OPS-R898.2")
async def test_plan_returns_engine_plan_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import medulla.decision_client as decision_client

    declare_question_kinds(monkeypatch, "process_plan")
    monkeypatch.setattr(
        decision_client, "process_plan_request", _structural_request, raising=False
    )
    sent: list[tuple[str, dict[str, Any]]] = []
    digest = hashlib.sha256(PRINCIPAL.encode()).hexdigest()
    sealed = {"plan_digest": "sha256:p", "tasks": [{"task_id": "a"}]}

    async def engine(
        _context: Any, method: str, params: dict[str, Any], **_k: Any
    ) -> Any:
        sent.append((method, params))
        request = params["request"]
        record = {
            "caller_principal": f"principal:sha256:{digest}",
            "tenant_id": request["tenant_id"],
            "question": request["question"],
            "inputs": {"params": request["params"]},
            "record_id": "rec:plan",
            "record_digest": "d1",
            "answer": {"type": "process_plan", "value": sealed},
            "premises": [{"id": "binding:a"}, {"id": "other:x"}],
        }
        return {"records": [record]}

    async def graph(_context: Any) -> str:
        return "graph:one"

    async def pin(_context: Any, _tenant: str) -> dict[str, Any]:
        return {"component_id": "pin", "digest": "d"}

    from arbora.api.ops import plans

    monkeypatch.setattr(processes, "engine_send", engine)
    monkeypatch.setattr(processes, "caller_dispatch_graph", graph)
    monkeypatch.setattr(plans, "_feature_schema", pin)
    ctx = context()
    from tests.processes._support import SeesTheTool

    ctx.services["fleet_gateway"] = SeesTheTool()
    result = await processes.handle_process_plan(
        ctx, {"workflow_id": "wf", "version": 2}, _OPS["process.plan"]
    )
    assert result == {
        "plan": sealed,
        "plan_digest": "sha256:p",
        "bindings": [{"id": "binding:a"}],
        "decision_id": "rec:plan",
    }
    [(method, params)] = sent
    assert method == "Decide" and list(params) == ["request"]


@pytest.mark.spec("ARBORA-OPS-R898.4")
def test_a_step_approval_has_no_decision_operation_of_its_own() -> None:
    assert sorted(_OPS) == ["process.plan", "process.run"]
    run = _OPS["process.run"]
    assert run.scopes == frozenset({"process:run"})
    assert run.idempotency is Idempotency.KEY_REQUIRED
    assert "process.run" in processes.NATIVE_IDEMPOTENCY


@pytest.mark.spec("ARBORA-OPS-R898.6")
def test_refusals_map_to_stable_codes() -> None:
    from arbora.api.engine_errors import ENGINE_ERRORS
    from arbora.api.errors import _ARBORA_STATUS, ArboraErrorCode

    assert ENGINE_ERRORS["WORKFLOW_UNKNOWN"][0] == 404
    for code in ("PROCESS_STEP_UNBOUND", "PROCESS_PLAN_LOOP", "BRANCH_NO_ARM"):
        assert ENGINE_ERRORS[code][0] == 422
    assert _ARBORA_STATUS[ArboraErrorCode.PROCESS_PROMPT_UNRESOLVED] == 422


@pytest.mark.spec("ARBORA-OPS-R898.5")
async def test_run_binds_ports_and_starts_admitted_plan(
    monkeypatch: pytest.MonkeyPatch,
    main_shape: None,  # noqa: F811
    main_run_task: None,  # noqa: F811
) -> None:
    from tests.processes._support import PLAN, ProcessEngine, SeesTheTool, run_loop

    declare_question_kinds(
        monkeypatch, "process_plan", "branch_select", "decision_table_eval"
    )
    _plan_double(monkeypatch)
    engine = ProcessEngine()
    seen: dict[str, Any] = {}
    person = approver("tenant:one")

    async def loop(plan: Any, model: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs, plan=plan, session=current_session())
        return await run_loop(plan, model, **kwargs)

    ctx = context(key="run-1")
    leases = EngineLeases(lambda: 1_800_000_000_000)
    people = {"person:finance": ("role:finance",), "principal:one": ()}
    check = approval_check(leases, people, gate=no_gate)
    _bind_approvals(monkeypatch, ctx, check.host, engine)
    approved: list[str] = []

    async def wait(seconds: float) -> None:
        if seconds >= 30:  # the timeout never fires
            await asyncio.Event().wait()
        (item,) = [i for i, row in leases.rows.items() if row["status"] == "active"]
        person = person_context(leases, check.host, "person:finance", "role:finance")
        grant = leases.rows[item]["grant"]
        decision = {"approval_id": item, "decision": "approved", "reason": "ok"}
        decision["plan_digest"] = grant["request_digest"]
        await handle_approvals_decide(person, decision, None)  # type: ignore[arg-type]
        approved.append(grant["step_id"])

    ctx.caller.session, ctx.caller.request_id = person, "e" * 64
    ctx.services.update(
        process_wait=wait,
        fleet_gateway=SeesTheTool(),
        task_plan_model="model:one",
        process_question_schema=lambda _t, q: {"component_id": f"decide.schema.{q}"},
    )
    monkeypatch.setattr(processes, "engine_send", engine.send)
    monkeypatch.setattr(_plan_execution, "execute_task_plan", loop)
    params = {"workflow_id": "wf", "version": 2, "inputs": {}}
    done = await processes.handle_process_run(ctx, params, _OPS["process.run"])
    assert done["status"] == "completed" and done["plan_digest"] == PLAN["plan_digest"]
    # The person may decide approvals; the steps of the process may not.
    assert DECIDING & person.scopes == person.scopes - seen["session"].scopes
    # The run started the admitted plan with the ports bound and the prompt texts resolved.
    assert seen["ports"].decision is not None and seen["ports"].approval is not None
    assert seen["prompts"]["prompt:triage"].startswith("Triage")
    assert approved == ["ap"]
    assert done["tasks"]["b1"] == {"taken": ["x1"]}
    # The decision port sent Decide BranchSelect to the engine as the verified caller.
    assert _kinds(engine)[-1] == "branch_select"
    # The journal cites the plan, the branch verdict record and the approver.
    evidence = await (await processes.journal_for(ctx)).evidence(
        processes._run_key(ctx)
    )
    assert evidence["run"]["plan_digest"] == PLAN["plan_digest"]
    assert evidence["settled"]["branch_verdicts"] == ["rec:branch_select"]
    assert [a["approver"] for a in evidence["settled"]["approvals"]] == [
        "person:finance"
    ]
    # The same key again starts no second run and answers the settled outcome.
    again = await processes.handle_process_run(ctx, params, _OPS["process.run"])
    assert again["run_id"] == done["run_id"] and again["status"] == "completed"
    assert (done["end_reason"], again["end_reason"]) == ("COMPLETED", "COMPLETED")
    assert _kinds(engine).count("branch_select") == 1


@pytest.mark.spec("ARBORA-OPS-R898.5")
async def test_run_refuses_before_any_step_when_a_prompt_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.processes._support import PROMPTS, ProcessEngine, SeesTheTool

    declare_question_kinds(
        monkeypatch, "process_plan", "branch_select", "decision_table_eval"
    )
    _plan_double(monkeypatch)
    engine = ProcessEngine()
    monkeypatch.setattr(processes, "engine_send", engine.send)
    params = {"workflow_id": "wf", "version": 2, "inputs": {}}
    ctx = context(key="k1")
    ctx.services.update(task_plan_model="m", fleet_gateway=SeesTheTool())
    _bind_approvals(monkeypatch, ctx, None, engine)
    # An unresolved bound prompt refuses with its own code, before the ports bind.
    monkeypatch.delitem(PROMPTS, "prompt:ship")
    with pytest.raises(OperationRefused) as unresolved:
        await processes.handle_process_run(ctx, params, _OPS["process.run"])
    assert unresolved.value.code == "PROCESS_PROMPT_UNRESOLVED"
    assert unresolved.value.details == {"task_id": "x1"}
    assert [m for m, _p in engine.sent].count("KvCas") == 0  # nothing journaled


def _bind_approvals(
    monkeypatch: pytest.MonkeyPatch, ctx: Any, host: Any, engine: Any
) -> None:
    """The host's approval check, and the process key space on the engine double."""
    ctx.operation_services = SimpleNamespace(approvals=host, runtime=None)
    space = SimpleNamespace(send=engine.journal)
    monkeypatch.setattr(processes, "ProcessKeyValues", lambda *_args: space)


def _plan_double(monkeypatch: pytest.MonkeyPatch) -> None:
    import medulla.decision_client as decision_client

    from arbora.api.ops import plans

    async def pin(_context: Any, _tenant: str) -> dict[str, Any]:
        return {"component_id": "pin", "digest": "d"}

    async def graph(_context: Any) -> str:
        return "graph:one"

    monkeypatch.setattr(
        decision_client, "process_plan_request", _structural_request, raising=False
    )
    monkeypatch.setattr(plans, "_feature_schema", pin)
    monkeypatch.setattr(processes, "caller_dispatch_graph", graph)


def _kinds(engine: Any) -> list[str]:
    """The question kind of every ``Decide`` the recording engine received."""
    return [p["request"]["question"]["kind"] for m, p in engine.sent if m == "Decide"]


@pytest.mark.spec("ARBORA-OPS-R898.5")
async def test_a_tool_step_of_a_stored_process_calls_its_connector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The harness itself runs the plan here: no step has a caller but the governed one."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from arbora.core.settings import RuntimeConfig
    from tests.api.test_task_plans import Gateway, Invoke
    from tests.processes import _support

    def said(_messages: Any, info: Any) -> ModelResponse:
        # A step that thinks has no tool that calls a connector.
        assert {tool.name for tool in info.function_tools} <= {"update_plan"}
        return ModelResponse(parts=[TextPart(content="three records")])

    class Both(Gateway, _support.SeesTheTool):
        """It decides about a call and shows the tool to the person."""

    first, then = _support.PLAN["tasks"][:2]
    plan = {**_support.PLAN, "tasks": [first, then], "output_task_id": "a1"}
    monkeypatch.setattr(_support, "PLAN", plan)
    declare_question_kinds(monkeypatch, "process_plan")
    _plan_double(monkeypatch)
    engine, invoke = _support.ProcessEngine(), Invoke()
    monkeypatch.setattr(processes, "engine_send", engine.send)
    ctx = context(key="run-1")
    ctx.caller.session, ctx.caller.request_id = approver("tenant:one"), "f" * 64
    ctx.caller.credential_kind, ctx.caller.mfa_at_ms = "oidc", None
    leases = EngineLeases(lambda: 1_800_000_000_000)
    host = approval_check(leases, {}, gate=no_gate).host
    _bind_approvals(monkeypatch, ctx, host, engine)
    ctx.services.update(
        config=RuntimeConfig(),
        fleet_gateway=Both(),
        plan_step_invoke=invoke,
        task_plan_model=FunctionModel(said),
        process_question_schema=lambda _t, q: {"component_id": f"decide.schema.{q}"},
    )
    params = {"workflow_id": "wf", "version": 2, "inputs": {}}
    done = await processes.handle_process_run(ctx, params, _OPS["process.run"])
    assert (done["status"], done["output"]) == ("completed", "three records")
    assert invoke.effects == [("srv", "fetch", {})]
