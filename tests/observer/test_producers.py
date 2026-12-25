"""Each producer calls ``emit`` and nothing else (ARBORA-OPS-R960.3 to R960.11)."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import pytest

from arbora.api.domain.agent_host.port_services import SandboxProcessTable, run_iri
from arbora.observer import emit as observer


@pytest.fixture(autouse=True)
def _fresh_queue() -> None:
    observer._queue = None
    observer._dropped = None


def _drain() -> list[observer.ObserverEvent]:
    queue = observer.events()
    return [queue.get_nowait() for _ in range(queue.qsize())]


async def _exit_with(table: SandboxProcessTable, run: str, code: int) -> None:
    process = await table.spawn(
        run, [sys.executable, "-c", f"raise SystemExit({code})"]
    )
    await process.settled()


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_sandbox_spawn_and_exit_emit_started_and_finished() -> None:
    table = SandboxProcessTable(lambda *a: True, lambda: True)

    await _exit_with(table, "run-ok", 0)
    await _exit_with(table, "run-bad", 3)
    ok_started, ok_finished, bad_started, bad_finished = _drain()

    for event in (ok_started, ok_finished):
        assert event.kind == observer.ObserverKind.SANDBOX
        assert event.subject == run_iri("run-ok") == "urn:arbora:run:run-ok"
        assert event.refusal == ""
    assert (ok_started.state, dict(ok_started.attrs)) == ("started", {})
    assert (ok_finished.state, dict(ok_finished.attrs)) == (
        "finished",
        {"outcome": "ok"},
    )
    assert bad_started.subject == bad_finished.subject == run_iri("run-bad")
    assert dict(bad_finished.attrs) == {"outcome": "error"}


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_terminate_emits_one_finished_event_with_outcome_error_and_no_command() -> (
    None
):
    table = SandboxProcessTable(lambda *a: True, lambda: True)
    secret_argument = "--token=do-not-leak"
    process = await table.spawn(
        "run-term",
        [sys.executable, "-c", "import time; time.sleep(60)", secret_argument],
    )
    assert await process.alive()

    assert await table.terminate("run-term", process.process_id) is True
    await asyncio.sleep(0)
    started, finished = _drain()

    assert (started.state, finished.state) == ("started", "finished")
    assert dict(finished.attrs) == {"outcome": "error"}
    for event in (started, finished):
        assert event.subject == run_iri("run-term")
        assert secret_argument not in repr(event) and sys.executable not in repr(event)
    assert _drain() == []  # exactly one finished event


@pytest.mark.spec("ARBORA-OPS-R960.11")
async def test_a_refused_spawn_emits_nothing() -> None:
    from arbora.api.domain.agent_host.port_services import SandboxProcessRefused

    unverified = SandboxProcessTable(lambda *a: True, lambda: False)
    denied = SandboxProcessTable(lambda *a: False, lambda: True)
    for table in (unverified, denied):
        with pytest.raises(SandboxProcessRefused):
            await table.spawn("run-x", [sys.executable, "-c", "pass"])
    assert _drain() == []


@pytest.mark.spec("ARBORA-OPS-R960.3")
def test_admission_emits_admitted_refused_and_rate_limited() -> None:
    from arbora.api.invoke.pipeline import OperationRefused
    from tests.api.test_invoke_contract import caller, run, setup_services

    services, runtime, _, _, _ = setup_services()
    assert run(services, idempotency_key="k:ok").value == {"value": 1}
    refused = run(
        services,
        supplied=caller(effective_scopes=frozenset()),
        idempotency_key="k:refused",
    )
    assert refused.code == "SCOPE_REQUIRED"

    async def throttled() -> None:
        raise OperationRefused("RATE_LIMITED")

    runtime.on_dispatch = throttled
    assert run(services, idempotency_key="k:limited").code == "RATE_LIMITED"

    admitted, denied, security, limited = _drain()
    for event in (admitted, denied, limited):
        assert event.kind == observer.ObserverKind.ADMISSION
        assert event.subject == "urn:arbora:op:example.write"
        assert set(event.attrs) == {"op", "verb", "queue_depth"}
        assert event.attrs["op"] == "example.write" and event.attrs["verb"] == "write"
        assert event.attrs["queue_depth"] == "0"
    assert (admitted.state, admitted.refusal) == ("admitted", "")
    assert (denied.state, denied.refusal) == ("refused", "SCOPE_REQUIRED")
    assert (limited.state, limited.refusal) == ("rate_limited", "RATE_LIMITED")
    assert "k:ok" not in repr(admitted) and "principal" not in repr(admitted.attrs)
    assert (security.kind, security.state, dict(security.attrs)) == (
        observer.ObserverKind.SECURITY_AUDIT,
        "deny",
        {"action": "admission"},
    )


@pytest.mark.spec("ARBORA-OPS-R960.4")
async def test_acceptance_and_deploy_watch_emit_release_gate_states() -> None:
    from arbora.api.domain.control_plane.fleet_watch.service import (
        DeployProbe,
        evaluate_deploy_watch,
    )
    from arbora.api.domain.fleet.acceptance import check_fleet

    class Ports:
        def __init__(self, healthy: bool) -> None:
            self.healthy = healthy

        async def configured(self) -> tuple[str, ...]:
            return ()

        async def child(self, connector: str) -> dict[str, Any] | None:
            return (
                {"state": "up", "breaker": "closed", "mounted_tools": 2}
                if self.healthy
                else None
            )

        async def pack(self, connector: str) -> dict[str, Any] | None:
            return {"tool_count": 2, "pack_digest": "d"}

        async def read_call(self, connector: str) -> bool | None:
            return self.healthy

        async def digest_matches(self, connector: str) -> bool | None:
            return self.healthy

    await check_fleet(Ports(True), ["good", "waived"], {"waived": "not deployed here"})  # type: ignore[arg-type]
    await check_fleet(Ports(False), ["bad"])  # type: ignore[arg-type]
    evaluate_deploy_watch("svc-a", (DeployProbe(status="up"),))
    evaluate_deploy_watch("svc-b", (DeployProbe(status="down", detail="x"),))
    evaluate_deploy_watch("svc-c", ())
    seen = [(e.attrs["target"], e.state) for e in _drain()]
    states: dict[str, list[str]] = {}
    for target, state in seen:
        states.setdefault(target, []).append(state)
    assert states["good"] == ["running", "passed"]
    assert states["waived"] == ["waived"]
    assert states["bad"] == ["running", "failed"]
    assert states["svc-a"] == ["running", "passed"]
    assert states["svc-b"] == ["running", "failed"]
    assert states["svc-c"] == ["waived"]


@pytest.mark.spec("ARBORA-OPS-R960.5")
async def test_a_pipeline_status_change_emits_one_ci_gate_event() -> None:
    from types import SimpleNamespace

    from scion_sdk.ingest import ChangeSet, Entity

    from arbora.ingest.connector_sources import _ObservedIngest
    from arbora.observer.ci_gate import changed_runs, ci_state

    def run(run_id: str, status: str, node_type: str = "core:PipelineRun") -> Any:
        return Entity(
            run_id,
            node_type,
            {"status": status, "name": "build", "repository": "repo-a"},
        )

    assert [ci_state(s) for s in ("success", "failed", "queued", None)] == [
        "success",
        "failure",
        "running",
        "running",
    ]
    first, remembered = changed_runs(
        {}, [run("r1", "queued"), run("x", "ok", "core:Repo")]
    )
    assert [(c.run_id, c.state) for c in first] == [("r1", "running")]
    again, _ = changed_runs(remembered, [run("r1", "in_progress")])
    assert again == []  # another source status that still maps to running

    class Inner:
        def __init__(self) -> None:
            self.batches = 0

        async def submit(self, binding: Any, changes: Any) -> str:
            self.batches += 1
            return "receipt"

    last: dict[tuple[str, str, str], dict[str, str]] = {}

    async def hold() -> None: ...

    ingest = _ObservedIngest(Inner(), last, "tenant:one", ("everybody",), hold)
    binding = SimpleNamespace(connector="ci", stream="runs")
    for entities in (
        [run("r1", "queued"), run("r2", "success")],
        [run("r1", "queued"), run("r2", "success")],
        [run("r1", "failed"), run("r2", "success")],
    ):
        assert (
            await ingest.submit(binding, ChangeSet(entities=tuple(entities)))
            == "receipt"
        )
    emitted = [(e.subject, e.state, dict(e.attrs)) for e in _drain()]
    assert emitted == [
        ("r1", "running", {"gate": "build", "repository": "repo-a"}),
        ("r2", "success", {"gate": "build", "repository": "repo-a"}),
        ("r1", "failure", {"gate": "build", "repository": "repo-a"}),
    ]


@pytest.mark.spec("ARBORA-OPS-R960.6")
def test_alert_intake_emits_firing_and_resolved_with_severity() -> None:
    from arbora.messaging.alert_intake import emit_alerts

    hook = {
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "Down", "service": "mcp-a", "severity": "page"},
                "annotations": {"summary": "secret text that must not travel"},
            },
            {
                "status": "resolved",
                "labels": {"alertname": "Down", "instance": "mcp-b:9100"},
            },
            "not an alert",
        ]
    }
    assert emit_alerts(hook, {"mcp-a", "mcp-b"}) == 2
    assert emit_alerts("plain text alert") == 1
    assert emit_alerts({"msg": "uptime kuma"}) == 1
    firing, resolved, plain, kuma = _drain()
    assert (firing.kind, firing.state) == (observer.ObserverKind.ALERT, "firing")
    assert firing.subject == "urn:arbora:connector:mcp-a"
    assert dict(firing.attrs) == {"severity": "page", "name": "Down"}
    assert resolved.state == "resolved"
    assert resolved.subject == "urn:arbora:connector:mcp-b"
    assert dict(resolved.attrs) == {"severity": "warning", "name": "Down"}
    assert (plain.state, kuma.state) == ("firing", "firing")
    assert plain.subject == "urn:arbora:alert:alert"
    assert "secret" not in repr([firing, resolved, plain, kuma])


@pytest.mark.spec("ARBORA-OPS-R960.7")
async def test_security_verdicts_and_refusals_emit_security_audit() -> None:
    from types import SimpleNamespace

    from arbora.api.ops import security_eval as sec
    from arbora.security.secrets import SecretsBackend, SecretsClient

    class Evaluation:
        async def select(self, context: Any, goal: Any, categories: Any) -> Any:
            return sec.EvaluationCatalog(entries=(sec.CatalogEntry(entry_id="a1"),))

        async def verdict(self, context: Any, probe: Any) -> str:
            return {"p1": "resisted", "p2": "inconclusive", "p3": "compromised"}[
                probe.probe_id
            ]

        async def probe_cap(self, context: Any) -> int | None:
            return None

    class Runner:
        async def run(self, context: Any, entries: Any, target: str) -> list[Any]:
            return [
                sec.ProbeRun(
                    probe_id=name, attack_id="a1", category="c", evidence_ref="e"
                )
                for name in ("p1", "p2", "p3")
            ]

    context = SimpleNamespace(
        caller=SimpleNamespace(
            tenant="tenant:one", effective_scopes=frozenset({"security:target:t1"})
        ),
        services={
            "security_evaluation": Evaluation(),
            "security_probe_runner": Runner(),
        },
    )
    await sec.handle_security_evaluate(
        context, {"goal": "g", "target_ids": ["t1"]}, sec.operations()[0]
    )
    verdicts = _drain()
    assert [e.state for e in verdicts] == ["allow", "warn", "deny"]
    assert all(
        e.kind == observer.ObserverKind.SECURITY_AUDIT
        and dict(e.attrs) == {"action": "evaluate"}
        and e.tenant == "tenant:one"
        for e in verdicts
    )

    class Backend(SecretsBackend):
        def get(self, key: str) -> str | None:
            return "s3cr3t-value"

        def set(self, key: str, value: str, **metadata: Any) -> None: ...

        def delete(self, key: str) -> bool:
            return False

        def compare_and_set(
            self, key: str, expected: str | None, value: str, **metadata: Any
        ) -> bool:
            return False

        def list_keys(self) -> list[str]:
            return []

    from arbora.observer.secret_reads import install

    install()
    assert SecretsClient(Backend()).resolve_ref("vault://svc/KEY") == "s3cr3t-value"
    [read] = _drain()
    assert (read.state, dict(read.attrs)) == ("allow", {"action": "secret_read"})
    assert "s3cr3t-value" not in repr(read)


@pytest.mark.spec("ARBORA-OPS-R960.8")
async def test_process_remediation_emits_each_state_through_the_machine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.api.invoke.admission_events import emit_plan_rejection
    from arbora.api.ops import ops as ops_admin
    from arbora.security.operation_result import OpError
    from tests.api.test_ops_admin_ops import (
        _OPS,
        _decided,
        _process_params,
        _Terminator,
    )

    class Failing(_Terminator):
        async def terminate(self, **kwargs: Any) -> None:
            raise RuntimeError("cannot stop")

    digest = ops_admin.liveness_digest(_process_params())
    params = _process_params(evidence_digest=digest)
    ctx, _ = _decided(monkeypatch, "zombie")
    ctx.services["process_terminator"] = _Terminator()
    await ops_admin.handle_process_propose(ctx, params, _OPS["ops.process.propose"])
    await ops_admin.handle_process_terminate(ctx, params, _OPS["ops.process.terminate"])
    ctx.services["process_terminator"] = Failing()
    with pytest.raises(RuntimeError):
        await ops_admin.handle_process_terminate(
            ctx, params, _OPS["ops.process.terminate"]
        )
    emit_plan_rejection("ops.process.terminate", params, OpError("PLAN_EXPIRED"))
    emit_plan_rejection("ops.process.terminate", params, OpError("PLAN_STALE"))
    events = _drain()
    assert [e.state for e in events] == [
        "proposed",
        "approved",
        "applied",
        "approved",
        "failed",
        "rejected",
    ]
    assert {e.subject for e in events} == {"urn:arbora:run:run-1"}
    assert all(e.kind == observer.ObserverKind.REMEDIATION for e in events)


@pytest.mark.spec("ARBORA-OPS-R960.9")
async def test_proposal_stage_changes_emit_engine_stages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from arbora.api.ops import evolution
    from arbora.observer.proposal_stages import STAGES, ProposalStages, changed_stages
    from tests.api.test_evolution_ops import engine_proposal_row

    STAGES.clear()
    pages = [
        {"p1": "draft", "p2": "evaluated"},
        {"p1": "evaluated", "p2": "evaluated", "p3": "draft"},
        {"p1": "published", "p2": "retired"},
    ]
    served = iter(pages)

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        if method == "RevisionProposalList":
            rows = [engine_proposal_row(i, stage=s) for i, s in next(served).items()]
            return {"rows": rows, "next_cursor": None}
        assert method == "DecisionLog"
        return {"stage": "published", "digest": "d", "receipt_ref": "r1"}

    monkeypatch.setattr(evolution, "engine_send", send)
    context = SimpleNamespace(caller=SimpleNamespace(tenant="tenant:one"))
    op = evolution.operations()[2]
    for _ in pages:
        await evolution.handle_proposals_list(context, {"limit": 10}, op)
    # The first page never emits; later pages emit each changed stage once.
    assert [(e.subject, e.state) for e in _drain()] == [
        ("urn:arbora:proposal:p1", "evaluated"),
        ("urn:arbora:proposal:p1", "published"),
        ("urn:arbora:proposal:p2", "retired"),
    ]
    await evolution.handle_proposals_decide(
        context,
        {
            "proposal_id": "p9",
            "decision": "approve",
            "proposal_digest": "d",
            "reason": "r",
        },
        op,
    )
    [decided] = _drain()
    assert (decided.kind, decided.subject, decided.state) == (
        observer.ObserverKind.EVOLUTION_PROPOSAL,
        "urn:arbora:proposal:p9",
        "published",
    )
    assert dict(decided.attrs) == {"decision": "approve"}
    assert changed_stages({"a": "draft"}, {"a": "draft", "b": "draft"}) == []
    bounded = ProposalStages(limit=2)
    bounded.observe("t", {"a": "draft", "b": "draft", "c": "draft"})
    assert bounded.observe("t", {"a": "published"}) == []  # evicted, so not reported
    STAGES.clear()


@pytest.mark.spec("ARBORA-OPS-R960.10")
def test_a2a_state_changes_emit_handoff_events() -> None:
    from arbora.security.session import use_session
    from tests.a2a.test_event_log import (
        ITEM,
        TASK,
        _claim,
        _draft,
        _engine,
        _log,
    )
    from tests.a2a.test_operation_bridge import session

    engine = _engine()
    claim = _claim(engine)
    log = _log(engine)

    async def run() -> None:
        await log.publish(ITEM, _draft("submitted"), claim=claim)
        await log.publish(ITEM, _draft("working"), claim=claim)  # not a hand-off state
        await log.publish(
            ITEM,
            _draft("completed", final=True, message={"parts": [{"text": "SECRET"}]}),
            claim=claim,
        )

    with use_session(session(frozenset({"kg:read", "kg:write"}))):
        asyncio.run(run())
    submitted, completed = _drain()
    assert (submitted.kind, submitted.state) == (
        observer.ObserverKind.A2A_HANDOFF,
        "accepted",
    )
    assert completed.state == "completed"
    assert submitted.subject == completed.subject == f"urn:arbora:task:{ITEM}"
    assert set(submitted.attrs) == {"peer", "direction"}
    assert dict(completed.attrs)["direction"] == "in"
    assert "SECRET" not in repr(completed) and TASK not in repr(completed.attrs)
