"""A refused act leaves an audit entry, and no event calls it admitted (R036.5, R960.3)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from arbora.api.invoke.eg_audit import EgAuditAdapter, ProcessAudit
from arbora.api.registry import Confirm, Effect, Verb
from arbora.observer import emit as observer
from tests.api.test_audit_evidence_forwarded import PROCESS
from tests.api.test_audit_names_the_caller import Engine
from tests.api.test_invoke_contract import caller, operation, run, setup_services

pytestmark = pytest.mark.spec("ARBORA-OPS-R036.5")


@pytest.fixture(autouse=True)
def _own_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(observer, "_queue", asyncio.Queue(maxsize=16))


def _states() -> list[str]:
    queue, found = observer._queue, []
    assert queue is not None
    while not queue.empty():
        event = queue.get_nowait()
        if event.kind == observer.ObserverKind.ADMISSION:
            found.append(event.state)
    return found


def test_a_refused_act_is_recorded_and_the_answer_stays_the_same() -> None:
    services, runtime, audit, _, _ = setup_services()
    plain = run(services, supplied=caller(effective_scopes=frozenset()))

    assert plain.code == "SCOPE_REQUIRED" and not runtime.calls
    begun, ended = audit.events
    for entry in (begun, ended):
        assert (entry["op"], entry["principal"]) == (
            "example.write",
            caller().principal,
        )
        assert entry["refusal"] == "SCOPE_REQUIRED"
        assert entry["request_id"] != caller().request_id
    assert ended["result_status"] == "REFUSED" and ended["audit_ref"]
    assert _states() == ["refused"]

    audit.events.clear()
    audit.fail_reserve = True
    unrecorded = run(services, supplied=caller(effective_scopes=frozenset()))
    assert (unrecorded.code, unrecorded.details) == (plain.code, plain.details)
    lost = services.side_records.view()
    assert lost == {"refused_act": {"lost": 1, "failing": True}}

    audit.fail_reserve = False
    assert run(services, supplied=caller(effective_scopes=frozenset())).code
    assert services.side_records.view()["refused_act"]["failing"] is False


def test_the_engine_gets_the_entry_as_denied() -> None:
    engine = Engine()

    async def client(_tenant: str) -> Any:
        return engine

    adapter = EgAuditAdapter(ProcessAudit(client, lambda _tenant: PROCESS))
    services, *_ = setup_services(
        audit_preflight=adapter.preflight, audit_write=adapter.write
    )
    assert run(services, supplied=caller(effective_scopes=frozenset())).code

    assert [entry["status"] for entry in engine.entries] == ["reserved", "denied"]
    first, last = (json.loads(json.dumps(e["evidence"])) for e in engine.entries)
    assert first == last and first["refusal"] == "SCOPE_REQUIRED"
    assert first["actor"] == caller().principal


def test_a_refused_read_and_an_unknown_caller_leave_no_entry() -> None:
    read = operation(effect=Effect.READ, verb=Verb.ASK)
    services, _, audit, _, _ = setup_services(read)
    assert run(services, supplied=caller(effective_scopes=frozenset())).code
    services, _, unknown, _, _ = setup_services()
    assert run(services, supplied=caller(authenticated=False)).code == "UNAUTHENTICATED"
    assert run(services, params={"wrong": 1}).code == "INVALID_ARGUMENT"
    assert audit.events == [] and unknown.events == []
    assert _states() == ["refused"] * 3


def test_a_call_that_waits_for_a_person_is_held_and_not_admitted() -> None:
    op = operation(confirm=Confirm.PLAN)
    services, runtime, audit, _, _ = setup_services(op)
    plan = run(services)

    assert plan.code == "CONFIRMATION_REQUIRED" and plan.details["plan_ref"]
    assert _states() == ["held"] and audit.events == [] and not runtime.calls

    assert run(services, plan_ref=plan.details["plan_ref"]).value == {"value": 1}
    assert _states() == ["admitted"]


def test_a_refusal_of_the_engine_during_the_act_keeps_one_entry() -> None:
    from arbora.api.invoke.pipeline import OperationRefused

    services, runtime, audit, _, _ = setup_services()

    async def refuse() -> None:
        raise OperationRefused("POLICY_DENIED")

    runtime.on_dispatch = refuse
    assert run(services, idempotency_key="k:one").code == "POLICY_DENIED"
    assert [e["result_status"] for e in audit.events] == ["PENDING", "POLICY_DENIED"]
    assert _states() == ["admitted"]
