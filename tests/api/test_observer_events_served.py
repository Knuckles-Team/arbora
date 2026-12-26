"""``events.list`` serves one cursor read over the tenant observer log (ARBORA-OPS-R960.1)."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import engine_calls
from arbora.api.ops import observer_events as events

KINDS = [
    "admission", "release_gate", "ci_gate", "alert", "security_audit",
    "remediation", "evolution_proposal", "a2a_handoff", "sandbox", "query", "decision",
]  # fmt: skip


def _log(size: int = 5) -> list[dict[str, Any]]:
    return [
        {
            "seq": number,
            "kind": KINDS[number % len(KINDS)],
            "at_ms": 1_700_000_000_000 + number,
            "subject": f"urn:arbora:subject:{number}",
            "state": "ok",
            "refusal": "",
            "attrs": {"n": str(number)},
        }
        for number in range(1, size + 1)
    ]


def _engine(monkeypatch: pytest.MonkeyPatch, log: list[dict[str, Any]], first: int = 1):
    sent: list[tuple[str, dict[str, Any]]] = []

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        sent.append((method, params))
        after = params.get("after_seq")
        if after is not None and after + 1 < first:
            raise EngineRefusal("CURSOR_EXPIRED", details={"first_retained_seq": first})
        kinds = params.get("kinds")
        rows = [
            row
            for row in log
            if row["seq"] > (after or 0) and (not kinds or row["kind"] in kinds)
        ]
        page = rows[: params["limit"]]
        more = len(rows) > len(page)
        return {"events": page, "next_after_seq": page[-1]["seq"] if more else None}

    monkeypatch.setattr(events, "engine_send", send)
    return sent


async def _call(**params: Any) -> dict[str, Any]:
    full = {"kinds": None, "after_seq": None, "limit": 200, **params}
    return await events.handle_events_list(
        SimpleNamespace(), full, events.operations()[0]
    )


@pytest.mark.spec("ARBORA-OPS-R960.1")
async def test_events_list_pages_filters_and_passes_cursor_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _engine(monkeypatch, _log(5), first=3)

    page = await _call(limit=2, after_seq=2)
    assert [e["seq"] for e in page["events"]] == [3, 4]
    assert page["next_after_seq"] == 4
    assert page["events"][0]["at"] == "2023-11-14T22:13:20.003Z"
    assert set(page["events"][0]) == {
        "seq", "kind", "at", "subject", "state", "refusal", "attrs",
    }  # fmt: skip
    last = await _call(after_seq=4)
    assert [e["seq"] for e in last["events"]] == [5] and last["next_after_seq"] is None

    filtered = await _call(kinds=["alert"], after_seq=2)
    assert [e["kind"] for e in filtered["events"]] == ["alert"]
    assert sent[-1] == (
        "ObserverList",
        {"limit": 200, "kinds": ["alert"], "after_seq": 2},
    )

    with pytest.raises(EngineRefusal) as expired:
        await _call(after_seq=0)
    assert expired.value.code == "CURSOR_EXPIRED"
    assert expired.value.details == {"first_retained_seq": 3}


@pytest.mark.spec("ARBORA-OPS-R960.1")
async def test_a_malformed_engine_page_refuses_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def send(*_: Any, **__: Any) -> Any:
        return {"events": "not a list"}

    monkeypatch.setattr(events, "engine_send", send)
    with pytest.raises(OperationRefused) as refused:
        await _call()
    assert refused.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R960.1")
def test_the_operation_is_a_read_with_its_scope_and_the_retained_cursor_detail() -> (
    None
):
    [op] = events.operations()
    assert (op.id, op.verb.value, op.effect.value) == (
        "observer.events.list",
        "ask",
        "read",
    )
    assert op.scopes == frozenset({"events:read"})
    assert engine_calls._refusal_details("CURSOR_EXPIRED", "first retained 42") == {
        "first_retained_seq": 42
    }
    assert engine_calls._refusal_details("INVALID_ARGUMENT", "first retained 42") == {}


class ObserverEngine:
    """The engine observer log: it appends what arbora sends and adds its own two kinds."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def append(self, params: dict[str, Any], tenant: str = "") -> dict[str, int]:
        self.rows.append(
            {
                **params,
                "seq": len(self.rows) + 1,
                "at_ms": 1_700_000_000_000,
                "tenant": tenant,
            }
        )
        return {"seq": len(self.rows)}

    def list(self, params: dict[str, Any]) -> dict[str, Any]:
        rows = [
            r
            for r in self.rows
            if r["seq"] > (params.get("after_seq") or 0)
            and (not params.get("kinds") or r["kind"] in params["kinds"])
        ][: params["limit"]]
        return {"events": rows, "next_after_seq": None}


async def _drive_every_producer() -> None:
    """Run one real operation of each arbora producer; each only calls ``emit``."""
    from types import SimpleNamespace

    from scion_sdk.ingest import ChangeSet, Entity

    from arbora.api.domain.agent_host.port_services import SandboxProcessTable
    from arbora.api.domain.control_plane.fleet_watch.service import (
        DeployProbe,
        evaluate_deploy_watch,
    )
    from arbora.api.invoke.pipeline import invoke
    from arbora.api.registry import Surface
    from arbora.ingest.connector_sources import _ObservedIngest
    from arbora.messaging.alert_intake import emit_alerts
    from arbora.observer.machines import RemediationMachine
    from arbora.security.secrets import SecretsBackend, SecretsClient
    from tests.api.test_invoke_contract import caller, setup_services

    services, _, _, _, _ = setup_services()
    await invoke(
        "example.write",
        {},
        caller(),
        Surface.HTTP,
        services=services,
        idempotency_key="k:one",
    )  # admission
    evaluate_deploy_watch("svc", (DeployProbe(status="up"),))  # release_gate

    class Inner:
        async def submit(self, binding: Any, changes: Any) -> None: ...

    stated = {"status": "failed", "name": "build", "repository": "r"}
    run_entity = Entity("run-1", "core:PipelineRun", stated)

    async def hold() -> None: ...

    await _ObservedIngest(Inner(), {}, "t", ("role:readers",), hold).submit(
        SimpleNamespace(connector="ci", stream="runs"),
        ChangeSet(entities=(run_entity,)),
    )  # ci_gate
    emit_alerts(
        {"alerts": [{"status": "firing", "labels": {"alertname": "A"}}]}
    )  # alert

    class Backend(SecretsBackend):
        def get(self, key: str) -> str | None:
            return "v"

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
    SecretsClient(Backend()).get("svc/KEY")  # security_audit
    RemediationMachine("urn:arbora:run:r1").start()  # remediation
    from arbora.observer.emit import ObserverKind, emit

    emit(ObserverKind.EVOLUTION_PROPOSAL, "urn:arbora:proposal:p1", "published")
    emit(ObserverKind.A2A_HANDOFF, "urn:arbora:task:t1", "accepted")
    table = SandboxProcessTable(lambda *a: True, lambda: True)
    process = await table.spawn("run-1", [sys.executable, "-c", "pass"])
    await process.settled()  # sandbox


@pytest.mark.spec("ARBORA-OPS-R960.12")
async def test_each_producer_appears_in_events_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import medulla.generated as generated

    from arbora.observer import drain as drain_module
    from arbora.observer import emit as observer

    observer._queue = None
    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) | {"ObserverAppend"}
    )
    engine = ObserverEngine()
    await _drive_every_producer()
    # The engine appends its own two kinds when a query and a decision commit.
    engine.append({"kind": "query", "subject": "q1", "state": "answered", "attrs": {}})
    engine.append(
        {"kind": "decision", "subject": "d1", "state": "committed", "attrs": {}}
    )

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        return engine.append(params, tenant)

    task = asyncio.create_task(drain_module.drain(send))
    while observer.events().qsize():
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()

    async def list_send(
        context: Any, method: str, params: dict[str, Any], **_: Any
    ) -> Any:
        assert method == "ObserverList"
        return engine.list(params)

    monkeypatch.setattr(events, "engine_send", list_send)
    page = await _call()
    kinds = {event["kind"] for event in page["events"]}
    assert kinds == set(KINDS)
    for kind in KINDS:
        only = await _call(kinds=[kind])
        assert only["events"] and {e["kind"] for e in only["events"]} == {kind}
    assert all(event["at"].endswith("Z") for event in page["events"])


@pytest.mark.spec("ARBORA-OPS-R976")
async def test_query_event_attrs_carry_sources_and_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attrs = {
        "source_count": "2",
        "sources": "crm,wiki",
        "excluded": "billing:SOURCE_TIMEOUT,hr:SCOPE_DENIED",
        "duration_ms": "41",
    }
    engine = ObserverEngine()
    engine.append(
        {"kind": "query", "subject": "q1", "state": "answered", "attrs": attrs}
    )

    async def list_send(
        context: Any, method: str, params: dict[str, Any], **_: Any
    ) -> Any:
        return engine.list(params)

    monkeypatch.setattr(events, "engine_send", list_send)
    [event] = (await _call(kinds=["query"]))["events"]
    # The read passes the engine event through: it adds and drops nothing.
    assert event["attrs"] == attrs
