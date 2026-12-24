"""Every lease and job request arbora sends has only fields the engine takes.

The engine refuses an unknown field, so a request that a permissive double accepts can
fail in service. Each sender runs here against the parameter models of the installed
engine client (ARBORA-OPS-R958.1).
"""

from __future__ import annotations

import ast
import contextlib
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import arbora
from arbora.api.invoke import bootstrap
from arbora.api.invoke.service_caller import ServiceCallers
from arbora.api.ops import (
    engine_calls,
    evolution,
    governance,
    knowledge,
    operator_surface,
    program,
    schedules,
)
from arbora.fleet.loop_worker import LOOP_RUN_QUEUE, LoopBodyResult, LoopWorker
from arbora.knowledge.curator_scheduler import EngineCuration

pytestmark = pytest.mark.spec("ARBORA-OPS-R958.1")

#: The engine methods that lease work or run it as a job.
METHODS = frozenset(
    {
        "AdmitWorkerTask",
        "AnalyticsJob",
        "KnowledgeCuration",
        "Loops",
        "TaskQueueAck",
        "TaskQueueClaim",
        "TaskQueueEnqueue",
        "TaskQueueRenew",
        "WorkerRegister",
    }
)
_PROPOSAL = {
    "proposal_id": "proposal-1",
    "knowledge_kind": "skill",
    "target_ref": "skill:one",
    "flag_ids": ["flag-1"],
    "evidence_digest": "sha256:e",
    "edit": {"op": "update", "body_digest": "sha256:b"},
}


class _Wire:
    """Hold each request to the client's model, record it and answer from a table."""

    authenticated = True

    def __init__(self, **answers: Any) -> None:
        self.answers = answers
        self.sent: list[str] = []

    def use_verified_context(self, _claims: Any) -> Any:
        return contextlib.nullcontext()

    async def _send(
        self, method: str, params: Any, _graph: Any = None, **_keywords: Any
    ) -> Any:
        from medulla.generated import models

        getattr(models, f"Method{method}Params").model_validate(params)
        self.sent.append(method)
        return self.answers.get(method, {})


def _context(wire: _Wire) -> Any:
    caller = SimpleNamespace(
        tenant="t1", principal="p1", engine_claims={"principal": "p1"}
    )
    return SimpleNamespace(
        caller=caller, client=wire, idempotency_key="key-1", services={}
    )


async def _curation(wire: _Wire) -> None:
    @contextlib.asynccontextmanager
    async def as_service(_tenant: str, *, required_scopes: frozenset[str]) -> Any:
        yield wire

    async def invoke(*_args: Any) -> Any:
        raise AssertionError("no operation is invoked here")

    wire.answers["Loops"] = {"instance": {"lease": {"epoch": 4}}}
    curation = EngineCuration(
        ServiceCallers(
            process_session=lambda: SimpleNamespace(tenant="t1"),
            runtime=SimpleNamespace(as_service=as_service),
            graph="g",
            invoke=invoke,
        )
    )
    epoch = await curation.claim("t1", "knowledge-curation")
    assert epoch == 4
    await curation.inputs("t1", "knowledge-curation", epoch)
    await curation.release("t1", "knowledge-curation", epoch)


async def _worker(wire: _Wire) -> None:
    class Body:
        async def run(self, _run: Any, heartbeat: Any) -> LoopBodyResult:
            await heartbeat()
            return LoopBodyResult("Succeeded")

    wire.answers |= {
        "AdmitWorkerTask": {"Granted": {"slots": 1, "grant_id": "grant-1"}},
        "TaskQueueClaim": {
            "task_id": "task-1",
            "queue": LOOP_RUN_QUEUE,
            "payload_ref": "loop-1",
        },
        "Loops": {"instance": {"state": "submitted"}},
    }
    tick = await LoopWorker(
        wire._send, Body(), worker_id="w1", host_iri="urn:host:1"
    ).run_once()
    assert tick.outcome == "Succeeded"


def _op_named(**fields: Any) -> Any:
    """An operation of which the handler reads the name only."""
    return SimpleNamespace(**fields)


async def _evolution(wire: _Wire) -> None:
    context, op = _context(wire), _op_named(id="evolution")
    wire.answers |= {
        "Loops": {"instance": {"state": "submitted"}},
        "TaskQueueEnqueue": {"task_id": "task-1"},
        "AnalyticsJob": {"state": "paused", "schedules": []},
    }
    loop = {"loop_id": "loop-1"}
    await evolution.handle_loops_status(context, loop, op)
    await evolution.handle_loops_run(context, loop, op)
    await evolution.handle_loops_pause(context, loop, op)
    await evolution.handle_schedules_list(context, {"limit": 5}, op)


def _of_a_schedule(op: Any) -> bool:
    return str(op.id).startswith("schedules.")


async def _schedules(wire: _Wire) -> None:
    timing = {
        "name": "n",
        "task_kind": "association.refresh",
        "spec": {"interval": {"every_ms": 1000, "start_ms": 0}},
        "period_s": 60,
        "max_run_s": 30,
        "max_tokens": 1000,
    }
    job = {"job_id": "job-1"}
    await schedules.handle_job_cancel(_context(wire), job, _op_named(id="jobs.cancel"))
    for op in filter(_of_a_schedule, schedules.operations()):
        whole = op.id in ("schedules.create", "schedules.update")
        params = timing if whole else {"name": "n", "limit": 5}
        await schedules.handle_schedule(_context(wire), params, op)


async def _governance(wire: _Wire) -> None:
    context, op = _context(wire), _op_named(id="governance")
    await governance.handle_quality_evaluate(context, {"target": "t"}, op)
    await governance.handle_profile_run(context, {"dataset": "d"}, op)


async def _knowledge(wire: _Wire) -> None:
    calls: dict[str, dict[str, Any]] = {
        "inputs": {"loop_id": "loop-1", "epoch": 1, "force": True, "limit": 5},
        "propose": {
            "loop_id": "loop-1",
            "epoch": 1,
            "proposal": _PROPOSAL,
            "body": "text",
        },
        "status": {"proposal_id": "proposal-1"},
        "metrics": {"from_ms": 0, "to_ms": 1},
    }
    for name, params in calls.items():
        handle = getattr(knowledge, f"handle_curation_{name}")
        await handle(_context(wire), params, SimpleNamespace(id=name))


async def _program(wire: _Wire) -> None:
    params = {
        "signature_ref": "sig:1",
        "corpus_ref": "corpus:1",
        "optimizer": "bootstrap_few_shot",
        "budget": {"max_candidates": 8, "seed": 7},
    }
    await program.handle_program_optimize(
        _context(wire), params, _op_named(id="program.optimize")
    )


async def _operator(wire: _Wire) -> None:
    context = _context(wire)
    wire.answers |= {
        "AnalyticsJob": {
            "schedules": [
                {"name": operator_surface.MAINTENANCE_SCHEDULE, "task_kind": "k"}
            ]
        }
    }
    await operator_surface.handle_maintenance_status(
        context, {}, _op_named(id="ops.maintenance.status")
    )
    await operator_surface.handle_engine(
        context,
        {"from": "2026-01-01T00:00:00Z", "to": "2026-01-02T00:00:00Z"},
        _op_named(id="schedule.tasks.read"),
    )


SENDERS: dict[str, Callable[[_Wire], Awaitable[None]]] = {
    "api/ops/evolution.py": _evolution,
    "api/ops/governance.py": _governance,
    "api/ops/knowledge.py": _knowledge,
    "api/ops/operator_surface.py": _operator,
    "api/ops/program.py": _program,
    "api/ops/schedules.py": _schedules,
    "fleet/loop_worker.py": _worker,
    "knowledge/curator_scheduler.py": _curation,
}


def _named(source: str) -> set[str]:
    return {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and node.value in METHODS
    }


def _methods_by_file() -> dict[str, set[str]]:
    root = Path(arbora.__file__).parent
    found = {
        path.relative_to(root).as_posix(): _named(path.read_text(encoding="utf-8"))
        for path in root.rglob("*.py")
    }
    return {name: methods for name, methods in found.items() if methods}


#: Says which methods remove data and sends none.
TABLE = "api/registry/engine_changes.py"


def test_every_file_that_names_such_a_method_has_a_sender_here() -> None:
    assert _methods_by_file().keys() - {TABLE} == SENDERS.keys()


@pytest.mark.parametrize("name", sorted(SENDERS))
async def test_each_request_has_only_fields_the_engine_takes(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def graph(_context: Any) -> str:
        return "g"

    for module in (
        bootstrap,
        engine_calls,
        evolution,
        governance,
        program,
        schedules,
    ):
        monkeypatch.setattr(module, "caller_dispatch_graph", graph)
    wire = _Wire()
    await SENDERS[name](wire)
    assert set(wire.sent) & METHODS == _methods_by_file()[name]
