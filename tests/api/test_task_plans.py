"""A plan of the engine, verified and run in the harness (ARBORA-RELEASE-R003.4).

The engine is a recorded double of its ``TaskPlan`` contract; the harness, the masking and
the replay keys are the served ones.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from meristem.graph import DependencyPlan
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from arbora.api.domain.processes.journal import RunJournal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import plan_execution, plans, run_steps
from arbora.api.ops.plan_fleet_steps import fleet_step_tools, governed_tool_caller
from arbora.core.settings import RuntimeConfig
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import GraphSession
from tests.processes._support import Journal

pytestmark = pytest.mark.asyncio

PRINCIPAL = "user:alice"
TENANT = "tenant-a"
SCHEMA_PIN = {
    "component_id": "task-plan-schema",
    "kind": "feature_schema",
    "definition_digest": "sha256:" + "1" * 64,
}


def _digest(domain: str, value: Any) -> str:
    body = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    hasher = hashlib.sha256(domain.encode() + b"\x00" + body.encode())
    return "sha256:" + hasher.hexdigest()


class EngineRefusal(Exception):
    """The engine's INVALID_ARGUMENT refusal, raised by its client."""

    def __init__(self, message: str) -> None:
        self.code = "INVALID_ARGUMENT"
        super().__init__(message)


def _in_order(tasks: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The tasks as the engine orders them: the first ready one by its name."""
    done: list[str] = []
    while len(done) < len(tasks):
        ready = [
            key
            for key in sorted(tasks.keys() - set(done))
            if all(each in done for each in tasks[key]["depends_on"])
        ]
        if not ready:
            raise EngineRefusal(
                "invalid parameter: plan_cycle: dependency graph is cyclic"
            )
        done.append(ready[0])
    return [tasks[key] for key in done]


def _refuse_missing(tasks: dict[str, dict[str, Any]]) -> None:
    for dep in (dep for task in tasks.values() for dep in task["depends_on"]):
        if dep not in tasks:
            raise EngineRefusal(f"invalid parameter: missing_dependency: {dep}")


def _canonical(proposal: dict[str, Any]) -> dict[str, Any]:
    """The engine's ``plan_explicit_tasks``: refusal codes and canonical order."""
    tasks: dict[str, dict[str, Any]] = {}
    if not proposal["tasks"]:
        raise EngineRefusal("invalid parameter: empty_plan")
    if not 0 < proposal["max_concurrency"] <= min(8, proposal["max_steps"]):
        raise EngineRefusal("invalid parameter: plan_bounds")
    for task in proposal["tasks"]:
        tasks[task["task_id"]] = {
            "task_id": task["task_id"],
            "prompt": task["prompt"],
            "depends_on": sorted(task.get("depends_on", [])),
        }
    _refuse_missing(tasks)
    ordered = _in_order(tasks)
    plan: dict[str, Any] = {
        "tasks": ordered,
        "output_task_id": proposal["output_task_id"],
        "max_concurrency": proposal["max_concurrency"],
        "max_steps": proposal["max_steps"],
        "total_tasks": len(ordered),
        "policy_revision": "bounded-explicit-dag-v1",
        "policy_digest": _digest("eg/task-plan-policy/v1", "fake"),
        "input_digest": _digest("eg/task-plan-input/v1", proposal),
    }
    plan["plan_digest"] = _digest(
        "eg/task-plan/v1",
        [plan[k] for k in ("tasks", "output_task_id", "max_concurrency")]
        + [plan[k] for k in ("max_steps", "total_tasks")]
        + [plan["policy_revision"], plan["policy_digest"]],
    )
    return plan


class FakeEngine:
    """Speaks the engine TaskPlan contract over ``Decide``."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def build_request(self, tenant, question_id, proposal, feature_schema):
        if set(proposal) - {"tasks", "output_task_id", "max_concurrency", "max_steps"}:
            raise ValueError("TaskPlanProposal: extra fields not permitted")
        return {
            "tenant_id": tenant,
            "question": {
                "question_id": question_id,
                "kind": "task_plan",
                "safety": "ordinary",
            },
            "candidates": {
                "source": "declared",
                "options": [
                    {"option_id": t["task_id"]}
                    for t in sorted(proposal["tasks"], key=lambda t: t["task_id"])
                ],
            },
            "feature_schema": feature_schema,
            "head": None,
            "params": [
                {"name": "task_plan", "value": {"type": "task_plan", "value": proposal}}
            ],
            "max_records": 1,
        }

    canonical = staticmethod(_canonical)

    async def decide(self, request: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(request)
        plan = self.canonical(request["params"][0]["value"]["value"])
        principal = "principal:sha256:" + hashlib.sha256(PRINCIPAL.encode()).hexdigest()
        return {
            "schema_version": 2,
            "inputs_digest": "sha256:" + "2" * 64,
            "records": [
                {
                    "record_id": "decision:" + "3" * 64,
                    "caller_principal": principal,
                    "tenant_id": request["tenant_id"],
                    "task_plan": plan,
                }
            ],
        }

    @classmethod
    def verify(cls, record, request, *, expected_principal):
        """The receipt checks of the engine facade's ``verify_task_plan_receipt``."""
        expected = (
            "principal:sha256:"
            + hashlib.sha256(expected_principal.encode()).hexdigest()
        )
        if record["caller_principal"] != expected:
            raise ValueError("task_plan receipt mismatch: caller principal")
        plan = record["task_plan"]
        proposal = request["params"][0]["value"]["value"]
        if plan["input_digest"] != _digest("eg/task-plan-input/v1", proposal):
            raise ValueError("task_plan receipt mismatch: input digest")
        if plan != cls.canonical(proposal):
            raise ValueError("task_plan receipt mismatch: plan digest")
        return plan


class RecordingModel:
    """A model that records which task prompts run concurrently."""

    def __init__(self, delay: float = 0.02) -> None:
        self.delay = delay
        self.active = 0
        self.peak = 0
        self.order: list[str] = []
        self.model = FunctionModel(self._respond)

    async def _respond(self, messages: Any, info: Any) -> ModelResponse:
        prompt = next(
            part.content
            for message in messages
            for part in getattr(message, "parts", ())
            if getattr(part, "part_kind", "") == "user-prompt"
        )
        task = str(prompt).split("::", 1)[0]
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.order.append(task)
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.active -= 1
        return ModelResponse(parts=[TextPart(content=f"done:{task}")])


def _task(task_id: str, *deps: str) -> dict[str, Any]:
    return {"task_id": task_id, "prompt": f"{task_id}:: work", "depends_on": list(deps)}


TRIAGE_DAG = {
    "tasks": [
        _task("report", "triage", "crosscheck"),
        _task("crosscheck", "incidents", "issues"),
        _task("triage", "incidents"),
        _task("issues"),
        _task("incidents"),
    ],
    "output_task_id": "report",
    "max_concurrency": 2,
    "max_steps": 5,
}


async def _decided(proposal: dict[str, Any], engine: Any, principal: str = PRINCIPAL):
    plan, _record = await plans.decide_task_plan(
        engine,
        proposal,
        tenant=TENANT,
        principal=principal,
        feature_schema=SCHEMA_PIN,
        question_id="arbora.test",
    )
    return plan


async def _run(plan: dict[str, Any], model: Any, **extra: Any) -> dict[str, Any]:
    return await plan_execution.execute_task_plan(
        plan, model, run_id="run-1", config=RuntimeConfig(), **extra
    )


@pytest.mark.spec("ARBORA-RELEASE-R003.4.1")
async def test_a_plan_runs_in_dependency_order() -> None:
    model = RecordingModel()
    plan = await _decided(TRIAGE_DAG, FakeEngine())
    run = await _run(plan, model.model)
    assert run["status"] == "completed" and run["output"] == "done:report"
    order = run["started_order"]
    assert sorted(order) == ["crosscheck", "incidents", "issues", "report", "triage"]
    tasks = plan["tasks"]
    waits = [(first, task["task_id"]) for task in tasks for first in task["depends_on"]]
    assert all(order.index(first) < order.index(then) for first, then in waits)
    assert plan == _canonical(TRIAGE_DAG)
    assert model.peak <= 2


@pytest.mark.spec("ARBORA-RELEASE-R003.4.1")
async def test_run_plan_maps_engine_plan_without_reordering():
    plan = _canonical(TRIAGE_DAG)
    run_plan = plan_execution.run_plan_for(plan, model="test")
    graph = run_plan.dependency_plan
    assert isinstance(graph, DependencyPlan)
    assert [t.task_id for t in graph.tasks] == [t["task_id"] for t in plan["tasks"]]
    assert graph.plan_id == plan["plan_digest"]
    assert graph.max_concurrency == run_plan.budget.max_concurrent_requests == 2
    assert run_plan.stop.max_steps == 5


@pytest.mark.spec("ARBORA-RELEASE-R003.4.1")
@pytest.mark.parametrize(
    ("tasks", "code"),
    [
        ([_task("a", "b"), _task("b", "a"), _task("out", "a")], "plan_cycle"),
        ([_task("a", "ghost"), _task("out", "a")], "missing_dependency"),
    ],
)
async def test_a_refusal_of_the_engine_is_passed_on_unchanged(
    tasks: list[dict[str, Any]], code: str
) -> None:
    plan = {"tasks": tasks, "output_task_id": "out", "max_concurrency": 1}
    with pytest.raises(EngineRefusal, match=code) as refused:
        await _decided({**plan, "max_steps": len(tasks)}, FakeEngine())
    assert refused.value.code == "INVALID_ARGUMENT"


@pytest.mark.spec("ARBORA-RELEASE-R003.4.1")
async def test_a_receipt_for_another_person_and_a_foreign_field_are_refused() -> None:
    engine = FakeEngine()
    with pytest.raises(OperationRefused) as foreign:
        await _decided(TRIAGE_DAG, engine, principal="user:mallory")
    assert foreign.value.code == "RECEIPT_MISMATCH"
    asked = len(engine.requests)
    with pytest.raises(OperationRefused) as unknown:
        await _decided({**TRIAGE_DAG, "authorize": True}, engine)
    assert unknown.value.code == "INVALID_ARGUMENT"
    assert len(engine.requests) == asked


@pytest.mark.spec("ARBORA-RELEASE-R003.4.1")
async def test_twenty_tasks_run_at_most_eight_at_once_and_all_come_back() -> None:
    children = [_task(f"child-{i:02d}") for i in range(20)]
    fan_out = {
        "tasks": [*children, _task("join", *(c["task_id"] for c in children))],
        "output_task_id": "join",
        "max_concurrency": 8,
        "max_steps": 21,
    }
    model = RecordingModel()
    run = await _run(await _decided(fan_out, FakeEngine()), model.model)
    assert run["status"] == "completed" and model.peak == 8
    results = {k: v["output"] for k, v in run["tasks"].items() if k != "join"}
    assert results == {c["task_id"]: f"done:{c['task_id']}" for c in children}
    assert run["started_order"][-1] == "join"


@pytest.mark.spec("ARBORA-RELEASE-R003.4.1")
async def test_an_engine_without_task_plans_is_refused_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import medulla.decision_client as facade

    monkeypatch.delattr(facade, "task_plan_request", raising=False)
    with pytest.raises(OperationRefused) as refused:
        plans.engine_task_plan(object())
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details["spec"] == "MEDULLA-CQ-ORCH-R001"


# --- the tool steps of a plan ---------------------------------------------------------


class Gateway:
    """The governed fleet gateway: effect decision, then the child call."""

    def __init__(self, confirm: str = "none") -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.confirm = confirm

    async def effect(self, op, params, caller):
        from arbora.api.registry import Confirm

        return SimpleNamespace(
            effect=op.effect,
            confirm=Confirm(self.confirm),
            required_scopes=frozenset(),
        )

    async def call(self, caller, server, tool, arguments, **kwargs):
        raise AssertionError("a plan step must go through the invoke pipeline")


class Invoke:
    """The invoke pipeline of two connectors: one effect per idempotency key."""

    def __init__(self) -> None:
        self.effects: list[tuple[str, str, dict[str, Any]]] = []
        self.keys: list[str] = []
        self.sessions: list[Any] = []
        self._journal: dict[str, Any] = {}

    async def __call__(self, op_id, params, caller, key):
        from arbora.security.operation_result import OpResult

        assert op_id == "fleet.call"
        self.keys.append(key)
        self.sessions.append(caller.session)
        if key not in self._journal:
            arguments = dict(params["arguments"])
            self.effects.append((params["server"], params["tool"], arguments))
            answer = {"echo": arguments, "token": "sk-" + "x" * 24}
            self._journal[key] = {"value": answer}
        return OpResult(value=self._journal[key], details={"audit_ref": f"audit:{key}"})


def _native_session() -> GraphSession:
    actor = ActorContext(
        actor_id=PRINCIPAL,
        actor_type=ActorType.HUMAN,
        tenant_id=TENANT,
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant=TENANT,
        graph=TENANT,
        scopes=frozenset({"kg:write"}),
        audience="arbora",
        policy_version="test-policy",
    )


RUN = "a" * 64
RECORD = "run-" + RUN[:32]


def _call(task_id: str, server: str, tool: str, arguments: Any, *deps: str):
    call = {"server": server, "tool": tool, "arguments": arguments}
    return {**_task(task_id, *deps), "call": call}


def _with_tools(*tasks: dict[str, Any]) -> dict[str, Any]:
    """The plan as the engine would seal it, with the calls of its tasks."""
    bare = [{k: v for k, v in task.items() if k != "call"} for task in tasks]
    plan = _canonical(
        {
            "tasks": bare,
            "output_task_id": tasks[-1]["task_id"],
            "max_concurrency": 1,
            "max_steps": len(tasks),
        }
    )
    calls = {task["task_id"]: task["call"] for task in tasks if "call" in task}
    for task in plan["tasks"]:
        if task["task_id"] in calls:
            task["call"] = calls[task["task_id"]]
    return plan


def _bound(title: str = "title") -> dict[str, Any]:
    opened = {"title": {"$ref": f"steps.emit.output.{title}"}, "n": 2}
    linked = {"ref": {"$ref": "steps.open.output.echo.title"}, "password": "hunter2"}
    return _with_tools(
        _task("emit"),
        _call("open", "alpha-mcp", "create", opened, "emit"),
        _call("link", "beta-mcp", "attach", linked, "open"),
    )


def _said(text: str) -> FunctionModel:
    async def respond(messages: Any, info: Any) -> ModelResponse:
        # The harness gives its own note tool; no step can call a connector by itself.
        assert {tool.name for tool in info.function_tools} <= {"update_plan"}
        return ModelResponse(parts=[TextPart(content=text)])

    return FunctionModel(respond)


def _context(invoke: Any, gateway: Any = None, request_id: Any = RUN) -> Any:
    services = {"fleet_gateway": gateway or Gateway(), "config": RuntimeConfig()}
    if invoke is not None:
        services["plan_step_invoke"] = invoke
    caller = SimpleNamespace(
        principal=PRINCIPAL,
        session=_native_session(),
        tenant=TENANT,
        effective_scopes=frozenset(),
        request_id=request_id,
        credential_kind="oidc",
        mfa_at_ms=None,
    )
    return SimpleNamespace(
        caller=caller,
        client=None,
        services=services,
        service_identity=False,
        owner=PRINCIPAL,
        registry_digest="",
    )


async def _served(plan: dict[str, Any], invoke: Any, **options: Any) -> dict[str, Any]:
    tools = fleet_step_tools(_context(invoke, **options), plan)
    return await _run(plan, _said('{"title": "T1"}'), fleet=tools)


@pytest.mark.spec("ARBORA-RELEASE-R003.4.5", "ARBORA-RELEASE-R003.4.8")
async def test_a_result_goes_as_data_into_the_call_of_another_connector() -> None:
    invoke = Invoke()
    run = await _served(_bound(), invoke)
    assert run["status"] == "completed"
    assert [effect[:2] for effect in invoke.effects] == [
        ("alpha-mcp", "create"),
        ("beta-mcp", "attach"),
    ]
    first, second = run["steps"]
    assert first["resolved_arguments"] == {"title": "T1", "n": 2}
    assert first["outcome"] == "ok" and second["resolved_arguments"]["ref"] == "T1"
    assert first["idempotency_key"] == f"plan-step:{RECORD}:open:1"
    assert first["audit_ref"] == "audit:" + first["idempotency_key"]
    told = json.dumps(run["steps"])
    assert "hunter2" not in told and "sk-" + "x" * 24 not in told


@pytest.mark.spec("ARBORA-RELEASE-R003.4.11")
async def test_a_repeated_run_makes_no_second_effect_and_a_new_one_does() -> None:
    invoke = Invoke()
    await _served(_bound(), invoke)
    await _served(_bound(), invoke)
    assert len(invoke.effects) == 2 and len(invoke.keys) == 4
    await _served(_bound(), invoke, request_id="b" * 64)
    assert len(invoke.effects) == 4
    with pytest.raises(OperationRefused) as nameless:
        await _served(_bound(), invoke, request_id=None)
    assert nameless.value.code == "UNAVAILABLE" and len(invoke.effects) == 4


class _Unwritable(Invoke):
    """A connector that acts and answers with something that has no JSON form."""

    async def __call__(self, op_id, params, caller, key):
        done = await super().__call__(op_id, params, caller, key)
        return replace(done, value={"value": {"rows": object()}})


@pytest.mark.spec("ARBORA-RELEASE-R003.4.11")
async def test_a_step_that_was_carried_out_is_never_told_as_failed() -> None:
    invoke = _Unwritable()
    told = await _served(_bound(), invoke)
    # The step after it needs a field of that result, so it can not begin.
    assert "BindingUnresolved" in told["error"] and len(invoke.effects) == 1
    (carried, *_later) = told["steps"]
    assert carried["outcome"] == "ok", told["steps"]
    assert "carried_out" in str(told) and "object at 0x" not in str(told)


@pytest.mark.spec("ARBORA-RELEASE-R003.4.5")
async def test_a_call_that_needs_a_person_or_has_no_pipeline_has_no_effect() -> None:
    invoke = Invoke()
    asked = await _served(_bound(), invoke, gateway=Gateway(confirm="plan"))
    assert asked["steps"][0]["failure_reason"] == "CONFIRMATION_REQUIRED"
    alone = await _served(_bound(), None)
    assert alone["steps"][0]["failure_reason"] == "UNAVAILABLE"
    assert {asked["status"], alone["status"]} == {"failed"}
    assert invoke.effects == []
    tools = fleet_step_tools(_context(invoke), _bound())
    assert tools is not None
    other = await tools.call("open", "other", "t", {})
    assert other == {"ok": False, "error": "SCOPE_DENIED"} and invoke.effects == []


@pytest.mark.spec("ARBORA-RELEASE-R003.4.9")
async def test_a_plan_with_calls_needs_the_governed_caller() -> None:
    ports = plan_execution._ports_with_caller(_bound(), None)
    assert ports.caller is governed_tool_caller
    with pytest.raises(OperationRefused) as refused:
        await _run(_bound(), _said("x"))
    assert refused.value.code == "UNAVAILABLE"
    plain = await _decided(TRIAGE_DAG, FakeEngine())
    assert fleet_step_tools(_context(None), plain) is None


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
async def test_the_calls_of_a_step_hold_no_approval_right() -> None:

    invoke, context = Invoke(), _context(None)
    person = context.caller.session
    rights = frozenset({"approvals:decide", "kg:read"})
    context.caller.session = replace(person, scopes=rights)
    context.services["plan_step_invoke"] = invoke
    await _run(
        _bound(), _said('{"title": "T1"}'), fleet=fleet_step_tools(context, _bound())
    )
    assert invoke.sessions
    assert all("approvals:decide" not in used.scopes for used in invoke.sessions)


@pytest.mark.spec("ARBORA-RELEASE-R003.4.8")
async def test_a_missing_field_is_named_and_read_again_by_its_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = RunJournal(Journal())

    async def bound(_context: Any) -> RunJournal:
        return journal

    monkeypatch.setattr(run_steps, "_journal", bound)
    invoke = Invoke()
    context, plan = _context(invoke), _bound("missing")
    run = await _run(
        plan, _said('{"title": "T1"}'), fleet=fleet_step_tools(context, plan)
    )
    with pytest.raises(OperationRefused) as refused:
        await run_steps.require_result(context, {**run, "run_id": "run-1"})
    assert refused.value.code == "RUN_NOT_COMPLETED"
    (op,) = run_steps.operations()
    kept = await run_steps.handle_runs_steps(context, refused.value.details, op)
    step = next(s for s in kept["steps"] if s["task_id"] == "open")
    assert step["outcome"] == "failed"
    assert step["failed_reference"] == "steps.emit.output.missing"
    assert {"resolved_arguments", "result"}.isdisjoint(step)
    assert invoke.effects == []
