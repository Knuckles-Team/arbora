"""An agent proposal reaches a human decision through the invoke pipeline (ARBORA-OPS-R918.7)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import (
    operation,
    run,
    setup_services,
)

from arbora.access.approval_decision import principal_fingerprint
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.plan import EgPlanStore, PlanBinding, approval_id_for
from arbora.api.ops import approvals
from arbora.api.registry import Effect, Registry
from tests.api._support import make_verified_caller, service_session
from tests.api.approval_support import EngineLeases, approval_check, person_context

NOW = 5_000_000
PUBLISHING = {
    "gate_class": "publishing",
    "approver_roles": ["editors"],
    "expires_in_ms": 60_000,
}


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> int:
        return self.now


def _stack() -> tuple[Any, Any, Any, EngineLeases, Clock]:
    clock = Clock()
    leases = EngineLeases(clock)

    async def reader(_op: str, _tenant: str) -> dict[str, Any]:
        return PUBLISHING

    services, runtime, _, journal, _ = setup_services(
        registry=Registry([operation(effect=Effect.DESTRUCTIVE)]),
        gate_reader=reader,
        external_effect_operations=frozenset(),
    )
    check = approval_check(
        leases,
        {"person:ed": ("editors",)},
        gate=reader,
        plan_lease_kind="fixture.plan",
    )
    services = type(services)(
        **{
            **{f: getattr(services, f) for f in services.__dataclass_fields__},
            "plans": EgPlanStore(
                SimpleNamespace(control_leases=leases),
                lease_kind="fixture.plan",
                seal_key=b"x" * 32,
                clock_ms=clock,
                authority=check.authority,
            ),
            "approvals": check.host,
        }
    )
    return services, runtime, journal, leases, clock


def _agent() -> Any:
    return make_verified_caller("example:write")(
        principal="agent:one", session=service_session("agent:one")
    )


def _propose(services: Any) -> str:
    preview = run(services, supplied=_agent())
    assert preview.code == "CONFIRMATION_REQUIRED"
    return preview.details["plan_ref"]


def _decide(
    leases: EngineLeases, who: Any, ref: str, decision: str = "approved"
) -> Any:
    item = leases.rows[approval_id_for(ref)]
    return asyncio.run(
        approvals.handle_approvals_decide(
            who,
            {
                "approval_id": item["lease_id"],
                "decision": decision,
                "plan_digest": item["grant"]["request_digest"],
                "reason": "reviewed",
            },
            None,  # type: ignore[arg-type]
        )
    )


# spec: ARBORA-OPS-R918.7
def test_proposal_to_decision_runs_once_and_refusals_run_nothing() -> None:
    services, runtime, journal, leases, clock = _stack()
    editor = person_context(leases, services.approvals, "person:ed", "editors")

    # An unapproved plan runs no effect, whatever the proposer does.
    ref = _propose(services)
    pending = asyncio.run(
        approvals.handle_approvals_list(editor, {"limit": 50, "state": "pending"}, None)  # type: ignore[arg-type]
    )
    assert [i["gate_class"] for i in pending["items"]] == ["publishing"]
    unapproved = run(services, supplied=_agent(), plan_ref=ref)
    assert unapproved.code == "APPROVAL_REQUIRED" and not runtime.calls

    # The proposer cannot approve its own item.
    own = person_context(leases, services.approvals, "agent:one", "editors")
    with pytest.raises(Exception) as self_approval:
        _decide(leases, own, ref)
    assert getattr(self_approval.value, "code", "") == "SELF_APPROVAL"
    assert not runtime.calls

    # A denial leaves no effect.
    denied_ref = _propose(services)
    _decide(leases, editor, denied_ref, "denied")
    denied = run(services, supplied=_agent(), plan_ref=denied_ref)
    assert denied.code == "APPROVAL_DENIED" and not runtime.calls

    # An expiry leaves no effect.
    late_ref = _propose(services)
    clock.now += 60_001
    expired = run(services, supplied=_agent(), plan_ref=late_ref)
    assert expired.code == "PLAN_EXPIRED" and not runtime.calls
    clock.now = NOW

    # An approved plan runs once; a replay settles through the journal.
    _decide(leases, editor, ref)
    first = run(services, supplied=_agent(), plan_ref=ref)
    assert first.code == "OK"
    assert run(services, supplied=_agent(), plan_ref=ref) == first
    assert len(runtime.calls) == 1
    done = [r for _, r in journal.rows.values() if r.outcome.code == "OK"]
    assert len(done) == 1


@pytest.mark.spec("ARBORA-OPS-R918.15")
def test_a_closed_item_without_a_recorded_decision_changes_no_rule() -> None:
    services, _runtime, _journal, leases, clock = _stack()
    gate = GateResolution(
        "publishing", ("editors",), 60_000, "engine", subject="example.write"
    )
    binding = PlanBinding(
        "approvals.rules.set", "d", "agent:one", "tenant:one", "r", "g", "write", "plan"
    )
    binding = replace(binding, principal_kind="service")

    def consume(ref: str) -> Any:
        return asyncio.run(services.plans.consume(ref, binding, gate=gate))

    ref = asyncio.run(services.plans.issue(binding, {}, gate=gate))
    item = leases.rows[approval_id_for(ref)]
    item.update(
        status="consumed",
        revision=item["revision"] + 1,
        decided_by=principal_fingerprint("person:ed"),
        updated_at_ms=clock(),
    )
    refused = consume(ref)
    assert refused is not None and refused.code == "APPROVAL_REQUIRED"
    # The same rule change after a decision through the inbox is admitted.
    ref = asyncio.run(services.plans.issue(binding, {}, gate=gate))
    editor = person_context(leases, services.approvals, "person:ed", "editors")
    _decide(leases, editor, ref)
    assert consume(ref) is None
