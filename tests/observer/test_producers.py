"""Producers append through the one emit path (ARBORA-OPS-R960.5, .7, .9, .11)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import evolution, security_eval
from arbora.observer import emit as emit_module
from arbora.observer.ci_gate import CiGateObserver, ObservedIngest, changed_runs
from arbora.observer.emit import EventQueue
from arbora.observer.proposal_stages import ProposalStages
from arbora.security.operation_result import OpError


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> EventQueue:
    fresh = EventQueue()
    monkeypatch.setattr(emit_module, "QUEUE", fresh)
    return fresh


def _events(queue: EventQueue) -> list[Any]:
    found = []
    while queue.qsize():
        found.append(queue.get_nowait())
    return found


def _context(tenant: str = "tenant-a") -> Any:
    return SimpleNamespace(caller=SimpleNamespace(tenant=tenant))


@pytest.mark.spec("ARBORA-OPS-R960.5")
@pytest.mark.asyncio
async def test_a_pipeline_status_change_emits_one_ci_gate_event(
    queue: EventQueue,
) -> None:
    assert changed_runs({"a": "running"}, {"a": "running", "b": "success"}) == [
        ("b", "success")
    ]
    run = SimpleNamespace(
        id="urn:run:1",
        node_type="PipelineRun",
        properties={"status": "running", "gate": "unit", "repository": "arbora"},
    )
    other = SimpleNamespace(id="urn:x", node_type="Repository", properties={})

    class Inner:
        async def submit(self, binding: Any, changes: Any) -> str:
            return "receipt"

    ingest = ObservedIngest(Inner(), CiGateObserver("tenant-a"))
    binding = SimpleNamespace(connector="ci", stream="runs")

    def batch(status: str) -> Any:
        changed = SimpleNamespace(
            **{**run.__dict__, "properties": {**run.properties, "status": status}}
        )
        return SimpleNamespace(entities=(changed, other))

    assert await ingest.submit(binding, batch("running")) == "receipt"
    assert await ingest.submit(binding, batch("running")) == "receipt"  # unchanged
    await ingest.submit(binding, batch("completed"))  # any other status: running
    await ingest.submit(binding, batch("success"))
    emitted = _events(queue)
    assert [(e.kind, e.subject, e.state) for e in emitted] == [
        ("ci_gate", "urn:run:1", "running"),
        ("ci_gate", "urn:run:1", "running"),
        ("ci_gate", "urn:run:1", "success"),
    ]
    assert dict(emitted[0].attrs) == {"gate": "unit", "repository": "arbora"}
    assert {e.tenant for e in emitted} == {"tenant-a"}


@pytest.mark.spec("ARBORA-OPS-R960.7")
@pytest.mark.asyncio
async def test_security_verdicts_and_refusals_emit_security_audit(
    queue: EventQueue,
) -> None:
    from arbora.api.invoke.pipeline import observe_refusal

    probes = {
        "p1": security_eval.ProbeRun(
            probe_id="p1", attack_id="a", category="c", evidence_ref="e"
        ),
        "p2": security_eval.ProbeRun(
            probe_id="p2", attack_id="a", category="c", evidence_ref="e"
        ),
        "p3": security_eval.ProbeRun(
            probe_id="p3", attack_id="a", category="c", evidence_ref="e"
        ),
    }
    verdicts: dict[str, security_eval.Verdict] = {
        "p1": "resisted",
        "p2": "inconclusive",
        "p3": "compromised",
    }

    class Evaluation:
        async def verdict(
            self, context: Any, probe: security_eval.ProbeRun
        ) -> security_eval.Verdict:
            return verdicts[probe.probe_id]

    class Runner:
        async def run(
            self,
            context: Any,
            entries: security_eval.EvaluationCatalog,
            target_id: str,
        ) -> tuple[security_eval.ProbeRun, ...]:
            return tuple(probes.values())

    evaluation: Any = Evaluation()
    runner: Any = Runner()
    findings = await security_eval._findings(
        _context(),
        evaluation,
        runner,
        security_eval.EvaluationCatalog(),
        ("t1",),
    )
    assert [f.verdict for f in findings] == ["resisted", "inconclusive", "compromised"]
    emitted = _events(queue)
    assert [(e.kind, e.subject, e.state) for e in emitted] == [
        ("security_audit", "t1", "allow"),
        ("security_audit", "t1", "warn"),
        ("security_audit", "t1", "deny"),
    ]
    assert dict(emitted[0].attrs) == {"action": "evaluate"}

    caller: Any = SimpleNamespace(tenant="tenant-a")
    observe_refusal(caller, OpError("SCOPE_REQUIRED", {"missing_scopes": ["x"]}))
    observe_refusal(caller, OpError("SUBJECT_ACCESS_DENIED"))
    observe_refusal(caller, OpError("NOT_FOUND"))
    observe_refusal(None, OpError("SCOPE_REQUIRED"))
    refused = _events(queue)
    assert [(e.state, dict(e.attrs)) for e in refused] == [
        ("deny", {"action": "admission"}),
        ("deny", {"action": "admission"}),
    ]


@pytest.mark.spec("ARBORA-OPS-R960.9")
@pytest.mark.asyncio
async def test_proposal_stage_changes_emit_engine_stages(
    queue: EventQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "arbora.observer.proposal_stages.STAGES", ProposalStages(limit=4096)
    )
    pages = iter(
        [
            [("p1", "evaluated"), ("p2", "draft")],
            [("p1", "published"), ("p2", "draft")],
            [("p1", "published"), ("p2", "draft")],
        ]
    )

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        rows = [
            {"id": pid, "stage": stage, "digest": "d"} for pid, stage in next(pages)
        ]
        return {"rows": rows, "next_cursor": None}

    monkeypatch.setattr(evolution, "engine_send", send)
    params = {"limit": 10}
    for _ in range(3):
        await evolution.handle_proposals_list(
            _context(), params, evolution.operations()[0]
        )
    emitted = _events(queue)
    # The first page after a start only fills the map; the second shows one change.
    assert [(e.kind, e.subject, e.state) for e in emitted] == [
        ("evolution_proposal", "p1", "published")
    ]


@pytest.mark.spec("ARBORA-OPS-R960.11")
@pytest.mark.asyncio
async def test_sandbox_spawn_and_exit_emit_started_and_finished(
    queue: EventQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from arbora.api.domain.agent_host.port_services import SandboxProcessTable

    table = SandboxProcessTable(
        lambda *_: True, lambda: True, lambda run_id: "tenant-a"
    )
    secret_command = "print('SECRET-COMMAND-LINE')"
    process = await table.spawn(
        "run-1", [sys.executable, "-c", "import time; time.sleep(30)", secret_command]
    )
    assert await table.terminate("run-1", process.process_id)
    quiet = SandboxProcessTable(lambda *_: True, lambda: True)
    other = await quiet.spawn("run-2", [sys.executable, "-c", "pass"])
    await quiet.terminate("run-2", other.process_id)
    emitted = _events(queue)
    assert [(e.kind, e.subject, e.state) for e in emitted] == [
        ("sandbox", "run-1", "started"),
        ("sandbox", "run-1", "finished"),
    ]
    assert dict(emitted[0].attrs) == {}
    assert dict(emitted[1].attrs) == {"outcome": "error"}  # killed: not exit code 0
    assert all("SECRET-COMMAND-LINE" not in repr(e) for e in emitted)


@pytest.mark.spec("ARBORA-OPS-R960.6")
def test_alert_intake_emits_firing_and_resolved_with_severity(
    queue: EventQueue,
) -> None:
    from arbora.messaging.alert_intake import observe_alerts
    from arbora.observer.connector_owners import clear_owners, register_owner

    clear_owners()
    register_owner("graph-mcp", "tenant-a")
    body = {
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "Down",
                    "instance": "graph-mcp",
                    "severity": "critical",
                },
            },
            {
                "status": "resolved",
                "labels": {"alertname": "Down", "service": "graph-mcp"},
            },
            {
                "status": "firing",
                "labels": {"alertname": "Elsewhere", "instance": "unknown"},
            },
        ]
    }
    observe_alerts(body)
    observe_alerts("a plain text alert")  # no source connector: no tenant, no event
    emitted = _events(queue)
    assert [(e.kind, e.state, e.tenant) for e in emitted] == [
        ("alert", "firing", "tenant-a"),
        ("alert", "resolved", "tenant-a"),
    ]
    assert [dict(e.attrs) for e in emitted] == [
        {"severity": "critical", "name": "Down"},
        {"severity": "warning", "name": "Down"},  # absent severity reads warning
    ]
    assert emitted[0].subject == "urn:arbora:connector:graph-mcp"
    clear_owners()


@pytest.mark.spec("ARBORA-OPS-R960.4")
@pytest.mark.asyncio
async def test_acceptance_and_deploy_watch_emit_release_gate_events(
    queue: EventQueue,
) -> None:
    from arbora.api.ops import fleet_deploy_watch

    op = fleet_deploy_watch.operations()[1]
    ctx = _context()
    for probes in (({"status": "up"},), ({"status": "down"},), ()):
        await fleet_deploy_watch.handle_fleet_deploy_watch_evaluate(
            ctx, {"service": "checkout", "probes": probes}, op
        )
    emitted = _events(queue)
    assert [e.state for e in emitted] == [
        "running",
        "passed",
        "running",
        "failed",
        "running",
        "waived",
    ]
    assert {e.kind for e in emitted} == {"release_gate"}
    assert dict(emitted[0].attrs) == {"gate": "deploy_watch", "target": "checkout"}


@pytest.mark.spec("ARBORA-OPS-R960.7")
@pytest.mark.asyncio
async def test_credential_admission_emits_secret_read_without_a_value(
    queue: EventQueue,
) -> None:
    from tests.gateway.test_credential_authority import (
        _ASK,
        _authority,
        _Grants,
        _Receipts,
        decision,
    )

    authority = _authority(_Grants(decision()), _Receipts())
    async with authority.admitted(**_ASK):
        pass
    [event] = _events(queue)
    assert (event.kind, event.state, dict(event.attrs)) == (
        "security_audit",
        "allow",
        {"action": "secret_read"},
    )
    assert event.subject == f"urn:arbora:connector:{_ASK['connector']}"


@pytest.mark.spec("ARBORA-OPS-R960.10")
@pytest.mark.asyncio
async def test_a2a_state_changes_emit_handoff_events(queue: EventQueue) -> None:
    from arbora.a2a.event_log import A2AEventLog
    from arbora.core.settings import RuntimeConfig

    class Log(A2AEventLog):
        async def _item(self, item_id: str) -> dict[str, Any]:
            return {
                "work_item_id": item_id,
                "tenant": "tenant-a",
                "metadata": {"a2a_owner_ref": "peer-1", "a2a_event_seq": 0},
            }

    for sequence, state in (
        (1, "working"),
        (2, "working"),  # a later working event is no new hand-off
        (3, "completed"),
        (4, "failed"),
        (5, "rejected"),
        (6, "artifact"),
    ):
        Log._observe_handoff(
            await Log(lambda: None, config=RuntimeConfig())._item("t1"),
            {"state": state, "kind": "status-update", "message": "SECRET TEXT"},
            sequence,
        )
    emitted = _events(queue)
    assert [e.state for e in emitted] == ["accepted", "completed", "failed", "rejected"]
    assert dict(emitted[0].attrs) == {"peer": "peer-1", "direction": "in"}
    assert emitted[0].subject == "urn:arbora:a2a-task:t1"
    assert all("SECRET" not in repr(e) for e in emitted)


@pytest.mark.spec("ARBORA-OPS-R960.3")
@pytest.mark.asyncio
async def test_admission_emits_admitted_and_refused(
    queue: EventQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.api.invoke import pipeline
    from arbora.api.ops import _common
    from tests.api._served_pair import serve_both

    class Params(_common.Params):
        pass

    class Result(_common.Params):
        ok: bool = True

    op = _common.build_read_op(
        op_id="probe.admission",
        summary="Probe",
        examples=("probe",),
        params=Params,
        result=Result,
        handler="tests.observer.test_producers.never",
        scope="kg:read",
    )

    async def handler(operation: Any, arguments: Any, execution: Any) -> Any:
        return {"ok": True}

    scopes = frozenset({"kg:read"})
    await serve_both(op, handler, {}, scopes=scopes, verb="ask")
    admitted = _events(queue)
    assert admitted and all(e.state == "admitted" for e in admitted)
    assert {e.kind for e in admitted} == {"admission"}
    assert dict(admitted[0].attrs) == {"op": "probe.admission", "verb": "ask"}
    assert admitted[0].subject == "urn:arbora:operation:probe.admission"
    assert admitted[0].refusal is None

    async def refuse(call: Any) -> Any:
        return pipeline.OpError("POLICY_DENIED")

    monkeypatch.setattr(pipeline, "_admission_gate", refuse)
    await serve_both(op, handler, {}, scopes=scopes, verb="ask")
    refused = _events(queue)
    assert refused and all(
        (e.state, e.refusal) == ("refused", "POLICY_DENIED") for e in refused
    )
