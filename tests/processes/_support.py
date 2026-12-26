"""Structural doubles for process runs: the sealed plan, the main-shape harness, the engine.

The pinned meristem predates the control step kinds and ``HostPorts`` (``MERISTEM-RUN-R018``);
these doubles declare the main shapes so the real arbora mapping and ports run against them.
The run loop double executes the mapped plan in order and applies each control step through
the bound ports, exactly as the harness does for its received plan.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from typing import Any

import pytest

from tests.pin_lag.test_host_ports_pin_lag import main_shape  # noqa: F401

__all__ = [
    "PLAN",
    "PRINCIPAL",
    "Journal",
    "ProcessEngine",
    "SeesTheTool",
    "main_run_task",
    "no_gate",
    "run_loop",
]


class SeesTheTool:
    """The fleet for a person who may see the one tool of :data:`PLAN`."""

    async def tool_set(self, _caller: Any) -> dict[str, list[str]]:
        return {"servers": [], "tools": ["srv/fetch"]}

    async def catalog_item(self, _caller: Any, item_id: str) -> dict[str, Any] | None:
        return {"id": item_id} if item_id == "fleet:tool:srv/fetch" else None


class Journal:
    """The engine key-value journal: versioned values per ``(namespace, key)``."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], tuple[int, str]] = {}
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    async def __call__(
        self, method: str, params: dict[str, Any], key: str | None
    ) -> Any:
        self.calls.append((method, params, key))
        slot = (params["namespace"], params.get("key", ""))
        if method == "KvGet":
            version, value = self.rows.get(slot, (0, ""))
            return {"value": value, "version": version} if version else None
        if method == "KvCas":
            version = self.rows.get(slot, (0, ""))[0]
            if version != params["expected_version"]:
                error = RuntimeError("version mismatch")
                error.code = "CAS_CONFLICT"  # type: ignore[attr-defined]
                raise error
            self.rows[slot] = (version + 1, params["new"])
            return {"version": version + 1}
        entries = [
            {"value": value, "version": version}
            for (ns, k), (version, value) in sorted(self.rows.items())
            if ns == params["namespace"] and k.startswith(params["prefix"])
        ]
        return {"entries": entries}


async def no_gate(_op_id: str, _tenant: str) -> None:
    """The engine names no approval rule; a step's own item states its approvers."""
    return None


PRINCIPAL = "principal:one"
SCHEMA = {"component_id": "decide.schema.process"}

PLAN: dict[str, Any] = {
    "plan_digest": "sha256:plan",
    "output_task_id": "x1",
    "max_concurrency": 2,
    "max_steps": 10,
    "tasks": [
        {
            "task_id": "t1",
            "prompt": "",
            "depends_on": [],
            "call": {"server": "srv", "tool": "fetch", "arguments": {}},
        },
        {
            "task_id": "a1",
            "prompt": "prompt:triage",
            "depends_on": ["t1"],
            "assignee": "agent:triage",
        },
        {
            "task_id": "ap",
            "prompt": "",
            "depends_on": ["a1"],
            "approval": {"approver_role": "role:finance", "timeout_s": 30},
        },
        {
            "task_id": "b1",
            "prompt": "",
            "depends_on": ["ap"],
            "branch": {
                "kind": "exclusive",
                "arms": [
                    {"target_task_id": "x1"},
                    {"target_task_id": "x2"},
                ],
            },
        },
        {"task_id": "x1", "prompt": "prompt:ship", "depends_on": ["b1"]},
        {"task_id": "x2", "prompt": "prompt:hold", "depends_on": ["b1"]},
    ],
}

PROMPTS = {
    "prompt:triage": "Triage the fetched records.",
    "prompt:ship": "Ship the approved change.",
    "prompt:hold": "Hold the change for review.",
}


@pytest.fixture
def main_run_task(monkeypatch: pytest.MonkeyPatch) -> None:
    """``RunTask`` with the four control step fields of meristem ``main``."""
    import meristem.graph as graph

    base = graph.RunTask

    @dataclasses.dataclass(frozen=True)
    class RunTask(base):  # type: ignore[valid-type, misc]
        branch: Mapping[str, Any] | None = None
        join: Mapping[str, Any] | None = None
        decision: Mapping[str, Any] | None = None
        approval: Mapping[str, Any] | None = None

    monkeypatch.setattr(graph, "RunTask", RunTask)


def advisory(*options: str) -> dict[str, Any]:
    """The engine's advisory outcome of a control step: scored option ids."""
    return {
        "outcome": "advisory",
        "scores": [{"option_id": o, "score": {"value": 1 << 32}} for o in options],
    }


def decide_record(
    request: Mapping[str, Any], value: Mapping[str, Any]
) -> dict[str, Any]:
    """The engine's sealed record answering ``request`` for the test principal."""
    digest = hashlib.sha256(PRINCIPAL.encode()).hexdigest()
    return {
        "caller_principal": f"principal:sha256:{digest}",
        "tenant_id": request["tenant_id"],
        "question": request["question"],
        "inputs": {"params": request["params"]},
        "record_id": f"rec:{request['question']['kind']}",
        "record_digest": "d1",
        "answer": {"type": request["question"]["kind"], "value": dict(value)},
        "premises": [{"id": "binding:a1"}],
    }


class ProcessEngine:
    """The engine methods a process run reaches: ``Decide``, node reads and the journal."""

    def __init__(self, *, arm: str = "x1", tenant: str = "tenant:one") -> None:
        self.journal = Journal()
        self.arm, self.tenant = arm, tenant
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send(
        self, _context: Any, method: str, params: dict[str, Any], **_k: Any
    ) -> Any:
        self.sent.append((method, params))
        if method == "GetNodeProperties":
            text = PROMPTS.get(params["node_id"])
            return {"properties": {"content": text}} if text else {}
        if method == "Decide":
            return self._decide(params["request"])
        return await self.journal(method, params, None)

    def _decide(self, request: Mapping[str, Any]) -> dict[str, Any]:
        kind = request["question"]["kind"]
        if request["tenant_id"] != self.tenant:
            from arbora.api.errors import EngineRefusal

            raise EngineRefusal("WORKFLOW_UNKNOWN")
        if kind == "process_plan":
            return {"records": [decide_record(request, PLAN)]}
        record = decide_record(request, {})
        record["outcome"] = advisory(f"taken:{self.arm}", "default:false")
        return {"records": [record]}


class _Loop:
    """One run of the mapped plan: each control step goes through the bound ports."""

    def __init__(
        self, plan: Mapping[str, Any], run: Any, run_id: str, ports: Any
    ) -> None:
        self.plan, self.tasks, self.run_id, self.ports = (
            plan,
            run.dependency_plan.tasks,
            run_id,
            ports,
        )
        self.done: dict[str, Any] = {}
        self.skipped: set[str] = set()
        self.status = "completed"

    async def approve(self, task: Any) -> None:
        spec = task.approval
        outcome = await self.ports.approval(
            self.run_id, task.task_id, spec["approver_role"], 30, "plan"
        )
        self.done[task.task_id] = {"verdict": outcome.verdict}
        if outcome.verdict != "approve":
            self.status = "failed"
            self.skipped.update(t.task_id for t in self.tasks if t is not task)

    async def branch(self, task: Any) -> None:
        payload = {
            "plan_digest": self.plan["plan_digest"],
            "branch_task_id": task.task_id,
        }
        verdict = await self.ports.decision("BranchSelect", payload, task.task_id)
        arms = {a["target_task_id"] for a in task.branch["arms"]}
        self.skipped.update(arms - set(verdict.taken_task_ids))
        self.done[task.task_id] = {"taken": list(verdict.taken_task_ids)}

    async def step(self, task: Any) -> None:
        if task.approval:
            await self.approve(task)
        elif task.branch:
            await self.branch(task)
        elif task.call is None:
            self.done[task.task_id] = {"prompt": task.prompt}

    async def run(self) -> dict[str, Any]:
        for task in self.tasks:
            if task.task_id in self.skipped or set(task.depends_on) & self.skipped:
                self.skipped.add(task.task_id)
                continue
            await self.step(task)
        from arbora.core.run_end import end_of

        out = self.done.get(self.plan["output_task_id"])
        return {
            "status": self.status,
            "end_reason": end_of(self.status).value,
            "error": None,
            "output": json.dumps(out),
            "started_order": list(self.done),
            "tasks": self.done,
        }


async def run_loop(
    plan: Mapping[str, Any],
    model: Any,
    *,
    run_id: str,
    fleet: Any = None,
    ports: Any = None,
    prompts: Mapping[str, str] | None = None,
    config: Any = None,
) -> dict[str, Any]:
    """The harness double: apply the mapped plan's steps in order through the bound ports."""
    from arbora.api.domain.processes.run_plan import map_process_plan

    run = map_process_plan(plan, prompts or {}, model=model)
    return await _Loop(plan, run, run_id, ports).run()
