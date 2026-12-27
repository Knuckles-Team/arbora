"""The pipeline lets a trusted connector judge one call, and never more (ARBORA-OPS-R867.6)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import operation, run, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.errors import FleetRefusal
from arbora.api.invoke.autonomy import Verdict
from arbora.api.invoke.eg_audit import EgAuditAdapter
from arbora.api.ops.fleet import FleetCallParams, _sent_without_approval, operations
from arbora.api.registry import Confirm, Effect, Executor, PrincipalRule

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.6")

CALL = {"server": "commands", "tool": "run", "arguments": {"command": "look"}}


def _served(
    *, answer: Any = None, by_call: bool = True, pays: bool = False, **changes: Any
) -> Any:
    """A pipeline for one flagged tool; ``answer`` is a value or the refusal it raises."""

    async def decide(op: Any, params: Any, caller: Any) -> Any:
        return fleet_decision(
            effect=Effect.DESTRUCTIVE,
            confirm=Confirm.PLAN,
            effect_by_call=by_call,
            pays=pays,
            # As for each admitted tool: without a rule of its own a person decides.
            built_in_rule=True,
        )

    services, runtime, audit, journal, leases = setup_services(
        operation(id="fleet.call", params=FleetCallParams),
        **{"fleet_effect": decide, **changes},
    )

    async def answered() -> Any:
        if isinstance(answer, BaseException):
            raise answer
        return {"value": 1}

    runtime.on_dispatch = answered
    return SimpleNamespace(
        services=services, runtime=runtime, audit=audit, leases=leases
    )


def _run(served: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("idempotency_key", "key:one")
    return run(served.services, op_id="fleet.call", params=CALL, **kwargs)


def _asks_for_a_plan(served: Any, result: Any, *, sent: int) -> None:
    assert result.code == "CONFIRMATION_REQUIRED" and result.details["plan_ref"]
    assert result.details["effect"] == "destructive"
    assert len(served.runtime.calls) == sent


def test_a_harmless_call_runs_without_a_plan_and_is_audited_as_unapproved() -> None:
    served = _served()
    assert _run(served).code == "OK"
    (sent,) = served.runtime.calls
    assert sent[0].effect == Effect.WRITE and sent[2].fleet_decision.effect_by_call
    assert _sent_without_approval(sent[2], sent[0])
    assert served.leases.rows == {}


def test_both_audit_entries_say_that_no_approval_is_present() -> None:
    served = _served()
    _run(served)
    # The engine closes a reservation only for an outcome with the same evidence.
    reserved, outcome = map(EgAuditAdapter._evidence, served.audit.events)
    assert reserved == outcome
    assert outcome["approval"] == "absent"


#: The keys an audit outcome may carry beyond its reservation; the engine refuses others.
OUTCOME_KEYS = {
    "finding_classes",
    "hooks",
    "redaction_count",
    "rule_ids",
    "screen_verdict",
}


@pytest.mark.parametrize("answer", [None, FleetRefusal("CHILD_REFUSED", "c", "run")])
def test_the_audit_outcome_adds_only_the_keys_the_engine_accepts(answer: Any) -> None:
    served = _served(answer=answer)
    _run(served)
    reserved, outcome = (
        EgAuditAdapter._evidence(event) for event in served.audit.events
    )
    assert set(outcome) - set(reserved) <= OUTCOME_KEYS
    assert {key: outcome[key] for key in reserved} == reserved
    # No reservation knows the stated effect, so no key for it is ever sent.
    assert set(outcome) >= {"action_class", "approval"}
    assert "stated_effect" not in EgAuditAdapter.EVIDENCE_KEYS


def test_the_demand_of_the_connector_starts_the_ordinary_plan() -> None:
    served = _served(answer=FleetRefusal("APPROVAL_REQUIRED", "commands", "run"))
    first = _run(served)
    _asks_for_a_plan(served, first, sent=1)
    # A repeat of the same request is not sent again: the journal holds the answer.
    _asks_for_a_plan(served, _run(served), sent=1)

    async def done() -> Any:
        return {"value": 2}

    served.runtime.on_dispatch = done
    approved = _run(served, plan_ref=first.details["plan_ref"])
    assert approved.code == "OK"
    op, _, context = served.runtime.calls[-1]
    assert op.effect == Effect.DESTRUCTIVE
    assert not _sent_without_approval(context, op)


def test_any_other_refusal_is_the_answer_and_starts_no_plan() -> None:
    served = _served(answer=FleetRefusal("CHILD_REFUSED", "commands", "run"))
    assert _run(served).code == "CHILD_REFUSED"
    assert served.leases.rows == {}


@pytest.mark.parametrize(
    "asked",
    [{"require_plan": True}, {"resolved_from_intent": True}],
    ids=["caller asks for a plan", "only an intent was given"],
)
def test_a_caller_that_did_not_ask_to_run_gets_the_plan_first(asked: Any) -> None:
    served = _served()
    _asks_for_a_plan(served, _run(served, **asked), sent=0)


def test_a_tool_without_the_trusted_flag_is_never_sent_first() -> None:
    served = _served(by_call=False)
    _asks_for_a_plan(served, _run(served), sent=0)


def test_a_call_that_pays_is_never_sent_first() -> None:
    served = _served(pays=True)
    _asks_for_a_plan(served, _run(served), sent=0)


def test_a_call_that_a_write_gate_holds_needs_the_plan() -> None:
    async def hold(name: str, tenant: str, irreversible: bool) -> Any:
        return Verdict("require_confirmation", "uncalibrated")

    served = _served(autonomy=hold)
    _asks_for_a_plan(served, _run(served), sent=0)


@pytest.mark.parametrize(
    "decision",
    [
        fleet_decision(effect_by_call=True),
        fleet_decision(
            effect=Effect.ADMIN,
            confirm=Confirm.CONSOLE,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
            effect_by_call=True,
        ),
        fleet_decision(
            effect=Effect.DESTRUCTIVE,
            confirm=Confirm.PLAN,
            executor=Executor.SERVICE,
            credential_mode="service",
            executor_scopes=frozenset({"fleet:events"}),
            subject_id="component:1",
            effect_by_call=True,
        ),
        fleet_decision(
            effect=Effect.DESTRUCTIVE, confirm=Confirm.PLAN, effect_by_call="yes"
        ),
    ],
    ids=["write", "admin", "service", "not a boolean"],
)
def test_the_flag_on_any_other_authority_refuses_the_call(decision: Any) -> None:
    async def decide(op: Any, params: Any, caller: Any) -> Any:
        return decision

    served = _served(fleet_effect=decide)
    assert _run(served).code == "UNAVAILABLE"
    assert served.runtime.calls == []


def test_only_a_person_in_the_console_releases_a_hold() -> None:
    (release,) = [op for op in operations() if op.id == "fleet.server.release_hold"]
    assert release.effect is Effect.ADMIN and release.confirm is Confirm.CONSOLE
    assert release.principals is PrincipalRule.HUMAN_UNDELEGATED
