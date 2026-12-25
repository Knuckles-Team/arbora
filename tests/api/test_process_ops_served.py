"""A process runs over the served operations, waits at an approval and follows its branch (ARBORA-OPS-R898.8).

The engine is a recording loopback: ``Decide`` seals the plan and each control-step verdict,
and the key-value journal holds the run entries. The pinned meristem predates the control
step kinds and ``HostPorts``, so the run loop is the structural double of
``tests/processes/_support.py``; everything between the HTTP route and that loop is real:
the invoke pipeline, ``process.plan``, prompt resolution, the port binding and the run
journal. The approval check is a double that answers once the step has waited; how a person
decides the item is proven by ``tests/processes/test_run_journal.py``.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from tests.api._served_support import confirmable_invocation, person, route_methods
from tests.api.test_process_ops import _structural_request
from tests.pin_lag.test_host_ports_pin_lag import main_shape  # noqa: F401
from tests.processes._support import (
    PLAN,
    PROMPTS,
    SeesTheTool,
    advisory,
    decide_record,
    main_run_task,  # noqa: F401
    run_loop,
)
from tests.question_kinds import declare_question_kinds
from tests.test_served_operation_api import _call, _value, served  # noqa: F401, F811

KEY = "Idempotency-Key"
SCOPES = ("process:read", "process:run")


class LoopbackEngine:
    """``Decide``, node reads and the key-value journal of the recording engine."""

    def __init__(
        self, verdict: str, arm: str = "x1", tenant: str = "tenant:one"
    ) -> None:
        self.verdict_given, self.arm, self.tenant = verdict, arm, tenant
        self.filed: dict[str, dict[str, Any]] = {}
        self.asked = 0
        self.rows: dict[str, tuple[int, str]] = {}
        self.decides: list[str] = []

    def _control_outcome(self, kind: str) -> dict[str, Any]:
        if kind == "process_plan":
            return {}
        return {"outcome": advisory(f"taken:{self.arm}", "default:false")}

    def decide(self, params: dict[str, Any], who: str) -> Any:
        request = params["request"]
        kind = request["question"]["kind"]
        self.decides.append(kind)
        if request["tenant_id"] != self.tenant:
            from medulla import EngineResponseError

            raise EngineResponseError("WORKFLOW_UNKNOWN", "no such workflow")
        record = decide_record(request, PLAN if kind == "process_plan" else {})
        record.update(self._control_outcome(kind))
        import hashlib

        record["caller_principal"] = (
            "principal:sha256:" + hashlib.sha256(who.encode()).hexdigest()
        )
        return {"records": [record]}

    def node(self, params: dict[str, Any], _who: str) -> Any:
        text = PROMPTS.get(params["node_id"])
        return {"properties": {"content": text}} if text else {}

    def get(self, params: dict[str, Any], _who: str) -> Any:
        version, value = self.rows.get(params["key"], (0, ""))
        return {"value": value, "version": version} if version else None

    def cas(self, params: dict[str, Any], _who: str) -> Any:
        key, new = params["key"], json.loads(params["new"])
        version = self.rows.get(key, (0, ""))[0]
        assert version == params["expected_version"]
        self.rows[key] = (version + 1, json.dumps(new))
        return {"version": version + 1}

    async def journal(self, method: str, params: dict[str, Any], _key: Any) -> Any:
        return self.get(params, "") if method == "KvGet" else self.cas(params, "")

    async def file(self, _tenant: str, item: str, grant: Any, **_kw: Any) -> None:
        self.filed[item] = dict(grant)

    async def verdict(self, _tenant: str, item: str) -> dict[str, Any] | None:
        """Nobody has decided at the first question; then the approver has."""
        self.asked += 1
        if self.asked == 1:
            return None
        assert item in self.filed
        return {"verdict": self.verdict_given, "approver": "person:finance"}


def _env(
    harness: Any, monkeypatch: pytest.MonkeyPatch, engine: LoopbackEngine, tenant: str
) -> Any:
    import medulla.decision_client as decision_client

    from arbora.api.ops import plan_execution as _plan_execution
    from arbora.api.ops import plans, processes

    app, client = harness
    declare_question_kinds(
        monkeypatch, "process_plan", "branch_select", "decision_table_eval"
    )
    monkeypatch.setattr(
        decision_client, "process_plan_request", _structural_request, raising=False
    )

    async def pin(_context: Any, _tenant: str) -> dict[str, Any]:
        return {"component_id": "pin", "digest": "d"}

    monkeypatch.setattr(plans, "_feature_schema", pin)
    monkeypatch.setattr(plans, "_plan_model", lambda _c: "model:one")
    monkeypatch.setattr(_plan_execution, "execute_task_plan", run_loop)
    space = SimpleNamespace(send=engine.journal)
    monkeypatch.setattr(processes, "ProcessKeyValues", lambda *_args: space)
    monkeypatch.setattr(processes, "approvals_of", lambda _context: engine)
    monkeypatch.setattr(
        processes,
        "_published_schema",
        lambda _c: lambda _t, q: {"component_id": f"decide.schema.{q}"},
    )

    def decide(params: dict[str, Any], who: str) -> Any:
        request = params["request"]
        if request["question"]["kind"] == "autonomy_verdict":
            return client._autonomy_allow(request)
        return engine.decide(params, who)

    route_methods(
        client,
        {
            "Decide": decide,
            "GetNodeProperties": engine.node,
        },
        monkeypatch,
        {"fixture-verified": person("one", tenant=tenant, extra_scopes=SCOPES)},
    )
    return app


@pytest.fixture
def stack(monkeypatch: pytest.MonkeyPatch) -> Any:
    from arbora.api.ops import registry_factory

    # The process scopes are not in the pinned engine catalog yet; serve them as listed.
    monkeypatch.setattr(
        registry_factory,
        "apply_pending_scopes",
        lambda curated, _s: (list(curated), []),
    )
    # The served registry is composed once for each composer; this one is new.
    compose = registry_factory.get_registry
    monkeypatch.setattr(registry_factory, "get_registry", lambda: compose())
    from arbora.security import request_identity

    known = request_identity.session_scopes
    monkeypatch.setattr(
        request_identity, "session_scopes", lambda: frozenset(known()) | set(SCOPES)
    )
    import tests.test_served_operation_api as harness

    compose_host = harness.compose_served_invocation

    def with_fleet(*, bindings: Any, **kwargs: Any) -> Any:
        return compose_host(
            bindings={**bindings, "fleet_gateway": SeesTheTool()}, **kwargs
        )

    monkeypatch.setattr(harness, "compose_served_invocation", with_fleet)
    return confirmable_invocation(monkeypatch)


def _approvers_in_journal(engine: Any) -> list[list[str]]:
    """The people each journal row of a run names."""
    rows = [json.loads(v) for _n, v in engine.rows.values() if "settled" not in v]
    return [[one["approver"] for one in row.get("approvals", ())] for row in rows]


@pytest.mark.spec("ARBORA-OPS-R898.8")
def test_process_run_waits_for_approval_and_follows_branch(
    stack: Any,
    served: Any,  # noqa: F811
    main_shape: None,  # noqa: F811
    main_run_task: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = LoopbackEngine("approve", arm="x2")
    app = _env(served, monkeypatch, engine, "tenant:one")
    params = {"workflow_id": "wf", "version": 2}
    plan = _value(_call(app, "process.plan", params))
    assert plan["plan_digest"] == PLAN["plan_digest"]
    run = _value(_call(app, "process.run", params, **{KEY: "run-1"}))
    # The run waited at the approval, resumed on the approve and took the engine's arm.
    assert run["status"] == "completed"
    assert run["tasks"]["ap"] == {"verdict": "approve"}
    assert run["tasks"]["b1"] == {"taken": ["x2"]}
    assert "x1" not in run["tasks"] and "x2" in run["tasks"]
    assert engine.decides.count("branch_select") == 1
    (item,) = engine.filed.values()
    assert (item["proposer"], item["proposer_kind"]) == ("person:one", "human")
    assert item["approver_roles"] == ["role:finance"]
    assert ["person:finance"] in _approvers_in_journal(engine)
    # A replay of the key starts no second run.
    again = _value(_call(app, "process.run", params, **{KEY: "run-1"}))
    assert again["run_id"] == run["run_id"]
    assert engine.decides.count("branch_select") == 1


def _refused_run(app: Any, params: dict[str, Any]) -> dict[str, Any]:
    """How a run without a result is told."""
    refused = _call(app, "process.run", params, **{KEY: "r2"})
    error = refused.json()["error"]
    assert (refused.status_code, error["code"]) == (409, "RUN_NOT_COMPLETED")
    return dict(error["details"])


@pytest.mark.spec("ARBORA-OPS-R898.8")
def test_a_reject_ends_the_run_and_skips_the_dependents(
    stack: Any,
    served: Any,  # noqa: F811
    main_shape: None,  # noqa: F811
    main_run_task: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = LoopbackEngine("reject")
    app = _env(served, monkeypatch, engine, "tenant:one")
    params = {"workflow_id": "wf", "version": 2}
    end = _refused_run(app, params)
    assert end["end_reason"] == "RUN_FAILED"
    # The same key again reads the recorded end and starts no second run.
    assert _refused_run(app, params) == end
    kept = _value(
        _call(app, "runs.steps", {"run_id": end["run_id"], "attempt": end["attempt"]})
    )
    assert kept["end_reason"] == "RUN_FAILED"
    assert "ap" in kept["tasks"]
    assert "b1" not in kept["tasks"] and "x1" not in kept["tasks"]
    assert "branch_select" not in engine.decides


@pytest.mark.spec("ARBORA-OPS-R898.8")
def test_a_second_tenant_gets_workflow_unknown(
    stack: Any,
    served: Any,  # noqa: F811
    main_shape: None,  # noqa: F811
    main_run_task: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = LoopbackEngine("approve", tenant="tenant:two")  # the workflow is theirs
    app = _env(served, monkeypatch, engine, "tenant:one")
    refused = _call(app, "process.plan", {"workflow_id": "wf", "version": 2})
    assert refused.status_code == 404
    assert refused.json()["error"]["code"] == "WORKFLOW_UNKNOWN"
