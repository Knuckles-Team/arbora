"""The observer log is one served stream (ARBORA-OPS-R960, R960.1, R960.12)."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.ops import observer_events
from arbora.observer import emit as emit_module
from arbora.observer.drain import append_request, drain
from arbora.observer.emit import EventQueue, ObserverEvent
from arbora.pin_lag import medulla as pin_lag
from tests.api._lane_double import EngineDouble, context

OP = observer_events.operations()[0]


def _engine_serves(monkeypatch: pytest.MonkeyPatch, *methods: str) -> None:
    import medulla.generated as generated

    monkeypatch.setattr(pin_lag, "require_methods", lambda *_names: None)
    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) | set(methods)
    )

    async def send(client: Any, method: str, params: Any, graph: str, **keywords: Any):
        return await client._send(method, params, graph, **keywords)

    monkeypatch.setattr(generated, "send_by_id", send)


def _page(*events: dict[str, Any], next_after_seq: int | None = None) -> dict[str, Any]:
    return {"events": list(events), "next_after_seq": next_after_seq}


def _raw(seq: int, kind: str, **extra: Any) -> dict[str, Any]:
    return {
        "seq": seq,
        "kind": kind,
        "at_ms": 1_700_000_000_000 + seq,
        "attrs": {},
        **extra,
    }


@pytest.mark.spec("ARBORA-OPS-R960.1")
@pytest.mark.asyncio
async def test_events_list_pages_filters_and_passes_cursor_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _engine_serves(monkeypatch, "ObserverList")
    page = _page(
        _raw(
            41, "ci_gate", subject="urn:run:1", state="success", attrs={"gate": "unit"}
        ),
        _raw(42, "query", attrs={"sources": "a,b", "source_count": "2"}),
        next_after_seq=42,
    )
    client = EngineDouble(ObserverList=page)
    ctx = context(client, monkeypatch)
    answer = await observer_events.handle_observer_events_list(
        ctx, {"kinds": ["ci_gate", "query"], "after_seq": 40, "limit": 2}, OP
    )
    method, sent, graph, _ = client.sent[0]
    assert method == "ObserverList" and graph == "tenant-content"
    assert sent["request"] == {
        "limit": 2,
        "kinds": ["ci_gate", "query"],
        "after_seq": 40,
    }
    assert client.claims == [{"principal": "alice"}]  # the verified caller, no override
    assert answer["next_after_seq"] == 42
    first, second = answer["events"]
    assert first["at"] == "2023-11-14T22:13:20.041Z" and first["state"] == "success"
    assert first["refusal"] is None and first["attrs"] == {"gate": "unit"}
    assert second["attrs"] == {"sources": "a,b", "source_count": "2"}  # passed through
    # Defaults: no filters, limit 200.
    await observer_events.handle_observer_events_list(ctx, {}, OP)
    assert client.sent[1][1]["request"] == {"limit": 200}
    # A cursor below the retained window keeps the engine's own refusal.
    from medulla import EngineResponseError

    expired = EngineDouble(
        ObserverList=EngineResponseError("CURSOR_EXPIRED", "first=7")
    )
    with pytest.raises(EngineRefusal) as refused:
        await observer_events.handle_observer_events_list(
            context(expired, monkeypatch), {"after_seq": 1}, OP
        )
    assert refused.value.code == "CURSOR_EXPIRED"
    # A malformed page exposes nothing.
    bad = EngineDouble(ObserverList=_page({"seq": "x", "kind": "ci_gate", "at_ms": 1}))
    with pytest.raises(Exception) as malformed:
        await observer_events.handle_observer_events_list(
            context(bad, monkeypatch), {}, OP
        )
    assert getattr(malformed.value, "code", "") == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R960.1")
def test_the_observer_read_has_its_own_id_and_the_finance_read_keeps_events_list() -> (
    None
):
    from arbora.api.ops.registry_factory import get_registry

    ids = {op.id for op in get_registry()}
    assert "observer.events.list" in ids and "events.list" in ids
    assert OP.scopes == {"events:read"} and OP.effect.name == "READ"
    params = observer_events.ObserverEventsListParams
    for bad in ({"limit": 0}, {"limit": 501}, {"after_seq": -1}, {"kinds": ["nope"]}):
        with pytest.raises(ValueError):
            params.model_validate(bad)


class LoopbackLog:
    """An engine observer log: ``ObserverAppend`` stores, ``ObserverList`` pages.

    The engine itself appends ``query`` and ``decision`` events; the test makes
    the loopback do the same, since those producers belong to the engine.
    """

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def append(self, request: dict[str, Any]) -> dict[str, Any]:
        seq = len(self.rows) + 1
        self.rows.append({**request, "seq": seq, "at_ms": 1_700_000_000_000 + seq})
        return {"seq": seq}

    def list(self, params: dict[str, Any]) -> dict[str, Any]:
        request = params["request"]
        after = request.get("after_seq") or 0
        wanted = request.get("kinds")
        rows = [
            r
            for r in self.rows
            if r["seq"] > after and (not wanted or r["kind"] in wanted)
        ]
        rows = rows[: request.get("limit", 200)]
        return {"events": rows, "next_after_seq": rows[-1]["seq"] if rows else None}


@pytest.mark.spec("ARBORA-OPS-R960", "ARBORA-OPS-R960.12")
@pytest.mark.asyncio
async def test_each_producer_appears_in_events_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.a2a.event_log import A2AEventLog
    from arbora.api.domain.agent_host.port_services import SandboxProcessTable
    from arbora.api.invoke import pipeline
    from arbora.api.ops import evolution, fleet_deploy_watch
    from arbora.api.ops import ops as process_ops
    from arbora.messaging.alert_intake import observe_alerts
    from arbora.observer.ci_gate import CiGateObserver, ObservedIngest
    from arbora.observer.connector_owners import clear_owners, register_owner
    from arbora.observer.proposal_stages import ProposalStages
    from tests.api._served_pair import serve_both

    queue = EventQueue()
    monkeypatch.setattr(emit_module, "QUEUE", queue)
    log = LoopbackLog()
    _engine_serves(monkeypatch, "ObserverList", "ObserverAppend")
    client = EngineDouble(ObserverList=log.list)
    ctx = context(client, monkeypatch)
    tenant = "tenant-a"

    # admission and a security refusal: one operation served through ``invoke``.
    from arbora.api.ops import _common

    class Empty(_common.Params):
        pass

    class Done(_common.Params):
        ok: bool = True

    probe = _common.build_read_op(
        op_id="probe.served",
        summary="Probe",
        examples=("probe",),
        params=Empty,
        result=Done,
        handler="tests.api.test_observer_events_served.unused",
        scope="kg:read",
    )

    async def served(operation: Any, arguments: Any, execution: Any) -> Any:
        return {"ok": True}

    await serve_both(probe, served, {}, scopes=frozenset({"kg:read"}), verb="ask")
    pipeline.observe_refusal(
        SimpleNamespace(tenant=tenant), pipeline.OpError("SCOPE_REQUIRED")
    )
    # release_gate: a deploy watch.
    await fleet_deploy_watch.handle_fleet_deploy_watch_evaluate(
        ctx,
        {"service": "svc", "probes": ({"status": "up"},)},
        fleet_deploy_watch.operations()[1],
    )

    # ci_gate: a pipeline run changes status.
    class Inner:
        async def submit(self, binding: Any, changes: Any) -> None:
            return None

    run = SimpleNamespace(
        id="urn:run:9", node_type="PipelineRun", properties={"status": "success"}
    )
    await ObservedIngest(Inner(), CiGateObserver(tenant)).submit(
        SimpleNamespace(connector="ci", stream="runs"), SimpleNamespace(entities=(run,))
    )
    # alert.
    clear_owners()
    register_owner("graph-mcp", tenant)
    observe_alerts(
        {"alerts": [{"status": "firing", "labels": {"instance": "graph-mcp"}}]}
    )

    # remediation: a proposal enters the machine.
    process_ops._emit_remediation(ctx, "run-1", process_ops.RemediationMachine())
    # evolution_proposal: a stage change between two reads of the list.
    monkeypatch.setattr(
        "arbora.observer.proposal_stages.STAGES", ProposalStages(limit=16)
    )
    stages = iter(["evaluated", "published"])

    async def proposals(c: Any, method: str, params: Any, **_: Any) -> Any:
        return {"rows": [{"id": "p1", "stage": next(stages), "digest": "d"}]}

    monkeypatch.setattr(evolution, "engine_send", proposals)
    for _ in range(2):
        await evolution.handle_proposals_list(
            ctx, {"limit": 5}, evolution.operations()[0]
        )
    # a2a_handoff.
    A2AEventLog._observe_handoff(
        {"work_item_id": "t1", "tenant": tenant, "metadata": {"a2a_owner_ref": "peer"}},
        {"state": "completed"},
        3,
    )
    # sandbox.
    table = SandboxProcessTable(lambda *_: True, lambda: True, lambda run: tenant)
    process = await table.spawn("run-1", [sys.executable, "-c", "pass"])
    await table.terminate("run-1", process.process_id)

    # The one drain appends every queued event, in order, through ObserverAppend.
    sent = 0

    async def send(event: ObserverEvent) -> None:
        nonlocal sent
        log.append(append_request(event))
        sent += 1

    task = asyncio.get_running_loop().create_task(drain(send, queue))
    while queue.qsize():
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    # The engine appends its own two kinds.
    log.append({"kind": "query", "attrs": {"source_count": "1"}})
    log.append({"kind": "decision", "attrs": {}})

    answer = await observer_events.handle_observer_events_list(ctx, {"limit": 500}, OP)
    kinds = {event["kind"] for event in answer["events"]}
    assert kinds == set(observer_events.OBSERVER_KINDS)  # all eleven
    seqs = [event["seq"] for event in answer["events"]]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    only = await observer_events.handle_observer_events_list(
        ctx, {"kinds": ["sandbox"]}, OP
    )
    assert [e["state"] for e in only["events"]] == ["started", "finished"]
    clear_owners()


@pytest.mark.spec("ARBORA-OPS-R976")
@pytest.mark.asyncio
async def test_query_event_attrs_carry_sources_and_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _engine_serves(monkeypatch, "ObserverList")
    attrs = {
        "source_count": "3",
        "sources": "a,b,c",
        "excluded": "d:policy,e:stale",
        "duration_ms": "42",
    }
    client = EngineDouble(ObserverList=_page(_raw(7, "query", attrs=attrs)))
    answer = await observer_events.handle_observer_events_list(
        context(client, monkeypatch), {"kinds": ["query"]}, OP
    )
    [event] = answer["events"]
    assert event["attrs"] == attrs  # the engine event, passed through unchanged
