"""``fleet.call`` is judged by the tool it calls (ARBORA-OPS-R867.4)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from test_invoke_contract import engine_gate, operation, run, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.invoke.action_class import action_class, parent_class, shown_class
from arbora.api.invoke.autonomy import Verdict
from arbora.api.invoke.eg_audit import EgAuditAdapter
from arbora.api.invoke.gate_class import (
    NO_APPROVAL,
    STRICT_DEFAULT,
    engine_gate_reader,
    resolve_gate,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import bind_plan
from arbora.api.ops.approval_rule_admin import gate_subject
from arbora.api.ops.fleet import FleetCallParams
from arbora.api.registry import Confirm, Effect
from arbora.fleet.gateway_ops import annotation_effect

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.4")

TRUSTED = "fleet.call:git-host:add_label"
OTHER = "fleet.call:git-host:add_comment"


def _call(tool: str = "add_label", server: str = "git-host") -> dict[str, Any]:
    return {"server": server, "tool": tool, "arguments": {}}


def _served(effect: Effect = Effect.WRITE, **changes: Any):
    """A pipeline whose engine trusts exactly one tool; ``asked`` holds each question."""
    asked: list[tuple[str, bool]] = []

    async def verdict(name: str, tenant: str, irreversible: bool) -> str:
        asked.append((name, irreversible))
        if name == TRUSTED and not irreversible:
            return "allow"
        return Verdict("require_confirmation", "uncalibrated")

    async def decide(op: Any, params: Any, caller: Any) -> Any:
        confirm = Confirm.PLAN if effect is Effect.DESTRUCTIVE else Confirm.NONE
        return fleet_decision(effect=effect, confirm=confirm)

    fields = {"fleet_effect": decide, "autonomy": verdict, **changes}
    services, runtime, audit, _, leases = setup_services(
        operation(id="fleet.call", params=FleetCallParams), **fields
    )

    async def answered() -> dict[str, Any]:
        return {"value": 1}

    runtime.on_dispatch = answered
    return SimpleNamespace(
        services=services, runtime=runtime, audit=audit, leases=leases, asked=asked
    )


def _run(served: Any, params: dict[str, Any], **kwargs: Any) -> Any:
    kwargs.setdefault("idempotency_key", "key:one")
    return run(served.services, op_id="fleet.call", params=params, **kwargs)


def test_trust_in_one_tool_clears_no_other_tool() -> None:
    served = _served()
    assert _run(served, _call()).code == "OK"
    held = _run(served, _call("add_comment"), idempotency_key="key:two")
    assert held.code == "CONFIRMATION_REQUIRED"
    assert held.details["cause"] == "uncalibrated"
    elsewhere = _run(served, _call(server="wiki"), idempotency_key="key:three")
    assert elsewhere.code == "CONFIRMATION_REQUIRED"
    assert [name for name, _ in served.asked] == [
        TRUSTED,
        OTHER,
        "fleet.call:wiki:add_label",
    ]
    assert len(served.runtime.calls) == 1


def test_every_audit_event_names_the_called_tool() -> None:
    served = _served()
    assert _run(served, _call()).code == "OK"
    assert [event["action_class"] for event in served.audit.events] == [TRUSTED] * 2
    # The engine writer forwards it, and the grant a standing authorization used.
    sent = EgAuditAdapter._evidence(
        {"action_class": TRUSTED, "standing_authorization": "monitoring", "op": "x"}
    )
    assert sent == {"action_class": TRUSTED, "standing_authorization": "monitoring"}


@pytest.mark.spec("ARBORA-OPS-R867.3")
@pytest.mark.parametrize("trusted", [True, False], ids=["trusted", "standing grant"])
def test_the_audit_outcome_carries_the_evidence_of_its_reservation(
    trusted: bool,
) -> None:
    """The engine refuses to close a reservation under another evidence map."""
    standing = SimpleNamespace(
        grant_for=lambda op_id, principal: SimpleNamespace(id="monitoring")
    )
    served = _served(standing=standing)
    assert _run(served, _call("add_label" if trusted else "add_comment")).code == "OK"
    reserved, outcome = map(EgAuditAdapter._evidence, served.audit.events)
    expected = {"action_class": TRUSTED if trusted else OTHER}
    if not trusted:
        expected["standing_authorization"] = "monitoring"
    assert reserved == outcome == expected


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError(),
        OperationRefused("UNAVAILABLE", {"reason": "server starting"}),
        OperationRefused("NOT_FOUND"),
        PermissionError("fleet tool is not admitted"),
    ],
)
def test_a_tool_that_is_unresolved_while_its_server_starts_runs_nothing(
    failure: Exception,
) -> None:
    async def unresolved(op: Any, params: Any, caller: Any) -> Any:
        raise failure

    served = _served(fleet_effect=unresolved)
    refused = _run(served, _call())
    assert refused.code == "UNAVAILABLE" and refused.details["reason"]
    # The trust of the tool is not consulted, no plan is issued and nothing runs.
    assert served.asked == [] and served.leases.rows == {}
    assert served.runtime.calls == []


def test_a_server_that_does_not_answer_in_time_is_not_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(op: Any, params: Any, caller: Any) -> Any:
        await asyncio.sleep(30)

    monkeypatch.setattr("arbora.api.mcp.discovery.discovery_budget_s", lambda _: 0.01)
    served = _served(fleet_effect=slow)
    assert _run(served, _call()).code == "UNAVAILABLE"
    assert served.asked == [] and served.runtime.calls == []


def test_the_call_runs_once_its_server_is_up() -> None:
    ready: list[bool] = []

    async def starting(op: Any, params: Any, caller: Any) -> Any:
        if not ready:
            raise OperationRefused("UNAVAILABLE", {"reason": "server starting"})
        return fleet_decision(effect=Effect.WRITE)

    served = _served(fleet_effect=starting)
    assert _run(served, _call()).code == "UNAVAILABLE"
    ready.append(True)
    assert _run(served, _call()).code == "OK"
    assert len(served.runtime.calls) == 1


def test_calls_the_tool_makes_inside_its_connector_are_not_judged_as_its_own() -> None:
    """An inner call never reaches this pipeline: one call is one question, one audit pair."""
    inner: list[str] = []
    served = _served()

    async def connector() -> dict[str, Any]:
        # The connector's own gate judges this call, by the inner tool's name.
        inner.append("delete_label")
        return {"value": 1}

    served.runtime.on_dispatch = connector
    assert _run(served, _call()).code == "OK" and inner == ["delete_label"]
    assert served.asked == [(TRUSTED, False)]
    assert {event["action_class"] for event in served.audit.events} == {TRUSTED}


def test_a_destructive_tool_is_planned_under_its_own_class() -> None:
    questions: list[str] = []

    async def reader(name: str, tenant: str) -> Any:
        questions.append(name)
        return _rule("operators") if name == TRUSTED else None

    served = _served(Effect.DESTRUCTIVE, gate_reader=reader)
    preview = _run(served, _call())
    assert preview.code == "CONFIRMATION_REQUIRED"
    assert preview.details["action_class"] == TRUSTED
    assert questions == [TRUSTED]
    done = _run(served, _call(), plan_ref=preview.details["plan_ref"])
    assert done.code == "OK" and served.asked == [(TRUSTED, True)]
    # A plan for one tool never runs another.
    second = _run(served, _call(), idempotency_key="key:two")
    changed = _run(served, _call("add_comment"), plan_ref=second.details["plan_ref"])
    assert changed.code == "PLAN_MISMATCH" and len(served.runtime.calls) == 1


def test_a_destructive_tool_without_a_rule_says_which_rule_is_missing() -> None:
    async def no_rule(name: str, tenant: str) -> None:
        return None

    served = _served(Effect.DESTRUCTIVE, gate_reader=no_rule)
    preview = _run(served, _call())
    refused = _run(served, _call(), plan_ref=preview.details["plan_ref"])
    assert refused.code == "APPROVAL_REQUIRED"
    assert refused.details["action_class"] == TRUSTED
    assert served.runtime.calls == []


@pytest.mark.parametrize(
    ("annotations", "effect", "confirm"),
    [
        (None, Effect.DESTRUCTIVE, Confirm.PLAN),
        ({}, Effect.DESTRUCTIVE, Confirm.PLAN),
        ({"readOnlyHint": False}, Effect.DESTRUCTIVE, Confirm.PLAN),
        ({"destructiveHint": False}, Effect.WRITE, Confirm.NONE),
        ({"readOnlyHint": True}, Effect.READ, Confirm.NONE),
        (
            {"readOnlyHint": True, "destructiveHint": True},
            Effect.DESTRUCTIVE,
            Confirm.PLAN,
        ),
    ],
)
def test_a_tool_without_a_declared_effect_needs_a_plan(
    annotations: Any, effect: Effect, confirm: Confirm
) -> None:
    assert annotation_effect(annotations)[:2] == (effect, confirm)


def _rule(role: str, *, gate_class: str = "production_qa") -> dict[str, Any]:
    return {
        "gate_class": gate_class,
        "approver_roles": [role],
        "expires_in_ms": 60_000,
    }


def _reader(rules: dict[str, Any]):
    async def read(name: str, tenant: str) -> Any:
        answer = rules.get(name)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return read


def _gate(rules: dict[str, Any], name: str = TRUSTED) -> Any:
    return asyncio.run(resolve_gate(_reader(rules), name, "tenant-a"))


def test_a_rule_of_one_tool_gates_that_tool_and_the_general_rule_the_others() -> None:
    rules = {TRUSTED: _rule("editors"), "fleet.call": _rule("operators")}
    assert _gate(rules).approver_roles == ("editors",)
    assert _gate(rules, OTHER).approver_roles == ("operators",)
    assert _gate({TRUSTED: _rule("editors")}, OTHER) == STRICT_DEFAULT
    # Only an absent rule falls back: an unreadable one never yields a looser rule.
    general = {"fleet.call": {"gate": "none"}}
    assert _gate(general) == NO_APPROVAL
    assert _gate({**general, TRUSTED: {}}) == STRICT_DEFAULT
    assert _gate({**general, TRUSTED: RuntimeError("down")}) == STRICT_DEFAULT
    # No other operation has a second rule.
    assert _gate(general, "deploy.manifest.apply") == STRICT_DEFAULT


@pytest.mark.parametrize(
    ("gate", "expected"),
    [("unresolved", NO_APPROVAL), ("later_gate", STRICT_DEFAULT)],
)
def test_only_an_unresolved_engine_answer_falls_back(gate: str, expected: Any) -> None:
    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        named = params["request"]["operation"] == TRUSTED
        return {"gate": gate if named else "none"}

    read = engine_gate_reader(send)
    assert asyncio.run(resolve_gate(read, TRUSTED, "tenant-a")) == expected


@pytest.mark.parametrize(
    ("rules", "change", "gated_as"),
    [
        # A first rule for a tool replaces the general rule that covered it until now.
        (
            {"fleet.call": _rule("operators")},
            ("approvals.rules.set", "editors"),
            TRUSTED,
        ),
        (
            {"fleet.call": _rule("operators")},
            ("approvals.rules.set", "operators"),
            "approvals.rules.set",
        ),
        # Without its rule the tool falls back to a less strict general rule.
        (
            {TRUSTED: _rule("editors"), "fleet.call": {"gate": "none"}},
            ("approvals.rules.remove", None),
            TRUSTED,
        ),
        (
            {TRUSTED: _rule("editors"), "fleet.call": _rule("operators")},
            ("approvals.rules.remove", None),
            TRUSTED,
        ),
        # Also when the general rule is as strict: the bypass counts again afterwards.
        (
            {TRUSTED: _rule("editors"), "fleet.call": _rule("editors")},
            ("approvals.rules.remove", None),
            TRUSTED,
        ),
        (
            {TRUSTED: _rule("editors")},
            ("approvals.rules.remove", None),
            TRUSTED,
        ),
    ],
)
def test_a_rule_change_that_loosens_a_tool_is_gated_by_the_rule_it_replaces(
    rules: dict[str, Any], change: tuple[str, str | None], gated_as: str
) -> None:
    op_id, role = change
    params: dict[str, Any] = {"action_kind": TRUSTED}
    if role is not None:
        params |= {"required_role": role, "expiry_ms": 60_000}
    subject = gate_subject(op_id, params, _reader(rules), "tenant-a", ())
    assert shown_class(asyncio.run(subject)) == gated_as


def test_the_class_is_unambiguous_and_fits_the_engine_bound() -> None:
    assert action_class("memory.write", _call()) == "memory.write"
    assert action_class("fleet.call", _call()) == TRUSTED
    names = {
        action_class("fleet.call", _call("b:c", "a")),
        action_class("fleet.call", _call("c", "a:b")),
        action_class("fleet.call", _call("t|u")),
        action_class("fleet.call", _call("t,u")),
        action_class("fleet.call", _call("t" * 128, "s" * 128)),
        action_class("fleet.call", _call("t" * 127, "s" * 128)),
        action_class("fleet.call", {}),
        action_class("fleet.call", _call("a" * 64, "sha256")),
    }
    assert len(names) == 8
    assert all(len(name.encode()) <= 256 for name in names)
    assert {parent_class(name) for name in names} == {"fleet.call"}
    assert parent_class("fleet.call") is None
    assert action_class("fleet.call", _call("b:c", "a:")) == (
        "fleet.call:sha256:" + hashlib.sha256(b'["a:","b:c"]').hexdigest()
    )
    assert action_class("fleet.call", _call("a" * 64, "sha256")) != (
        "fleet.call:sha256:" + "a" * 64
    )


@pytest.mark.spec("ARBORA-OPS-R918.18")
def test_the_handler_binds_the_same_plan_that_was_approved() -> None:
    """Issue, use and proof of one call name the same arguments, masked the same way."""

    async def decide(op: Any, params: Any, caller: Any) -> Any:
        found = fleet_decision(effect=Effect.DESTRUCTIVE, confirm=Confirm.PLAN)
        return replace(
            found,
            secret_arguments=frozenset({"pin_text"}),
            plain_arguments=frozenset({"wallet_token"}),
        )

    served = _served(Effect.DESTRUCTIVE, fleet_effect=decide, gate_reader=engine_gate)
    call = {
        **_call(),
        "arguments": {"pin_text": "1234", "wallet_token": "w-7", "label": "bug"},
    }
    plan_ref = _run(served, call).details["plan_ref"]
    done = _run(served, call, plan_ref=plan_ref)
    assert done.code == "OK"
    ((op, params, context),) = served.runtime.calls
    grant = served.leases.rows[plan_ref]["grant"]
    again = bind_plan(op, params, context.caller, context.registry_digest).as_grant()
    assert again == {name: grant[name] for name in again}
    shown = json.loads(again["arguments"])
    assert shown["arguments.label"] == "bug"
    assert shown["arguments.wallet_token"] == "w-7"
    assert shown["arguments.pin_text"] == "[REDACTED_SECRET] text"
