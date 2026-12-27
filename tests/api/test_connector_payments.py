"""One judgement of what pays, at every place that treats money apart (R918.72).

A payment of a connector is an ordinary connector call by its operation. The tests ask for
one that a stored rule covers, or that has the built-in one.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.inner_calls import is_payment
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import _needs_approval, deciding_gate, is_run_question
from arbora.api.invoke.plan_refusals import ConfirmingPerson, PersonStanding
from arbora.api.registry import Confirm, Effect
from arbora.fleet import release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations
from arbora.fleet.gateway_ops import AdmittedTool, ConfirmingTools, FleetGateway
from tests.api._support import make_verified_caller
from tests.api.test_bypass_approvals import Mode
from tests.api.test_inner_calls import CALL, CREATE
from tests.api.test_single_person_approvals import (
    ALONE,
    NOW,
    ONE,
    Door,
    _gate,
    _refused,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.72")

#: A tool that pays, an operation that calls one, and the same two that cost nothing.
PAYS: dict[str, dict[str, str]] = {
    "the tool": {"pays": "yes"},
    "the inner call": {"inner": json.dumps({"effect": "destructive", "pays": True})},
}
COSTS_NOTHING: dict[str, dict[str, str]] = {
    "the tool": {"pays": ""},
    "the inner call": {"inner": json.dumps({"effect": "destructive", "pays": False})},
}


async def _asked(facts: dict[str, str], people: Any = ALONE, **more: str) -> Door:
    door = Door("fleet.call", "destructive", _gate(), people)
    door.binding = replace(door.binding, **facts, **more)
    return await door.propose()


@pytest.mark.parametrize("kind", PAYS)
async def test_the_own_confirmation_does_not_pay(kind: str) -> None:
    refused = await (await _asked(PAYS[kind])).confirm(own=True)
    assert refused.code == "APPROVAL_REQUIRED"
    assert await (await _asked(COSTS_NOTHING[kind])).confirm(own=True) is None


@pytest.mark.parametrize("kind", PAYS)
async def test_who_asked_pays_only_as_the_one_person_of_the_installation(
    kind: str,
) -> None:
    """``ONE`` has a second active person, who is no approver."""
    refused = await _refused(await _asked(PAYS[kind], ONE), "person:one")
    assert (refused.code, refused.details["reason"]) == (
        "SELF_APPROVAL",
        "another_approver_exists",
    )
    for free in (await _asked(COSTS_NOTHING[kind], ONE), await _asked(PAYS[kind])):
        assert (await free.decide("person:one"))["changed"] is True


@pytest.mark.parametrize(
    ("named", "reason"),
    [("", "second_factor_not_set_up"), ("mfa", "second_factor_too_old")],
)
@pytest.mark.parametrize("kind", PAYS)
async def test_what_an_agent_asked_for_pays_only_with_a_second_factor(
    kind: str, named: str, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ARBORA_CONFIRM_ACR", named)
    known = SimpleNamespace(actor=SimpleNamespace(person_id="person:one"))
    page = {"credential_kind": "bearer", "client": "page", "mfa_at_ms": None}
    door = await _asked(PAYS[kind], asked_over="agent run")
    monkeypatch.setattr(door.check.authority, "_provider", "idp")
    monkeypatch.setattr(door.check.authority, "_clients", frozenset({"page"}))
    refused = await _refused(door, "person:one", session=known, **page)
    assert refused.details["reason"] == reason


@pytest.mark.parametrize("kind", PAYS)
async def test_without_sign_in_nothing_pays(kind: str) -> None:
    here = PersonStanding.LOCAL
    for facts, approved in ((PAYS[kind], False), (COSTS_NOTHING[kind], True)):
        door = await _asked(facts)
        gate = deciding_gate(door.binding, door.gate)
        assert gate.money is not approved  # the local decision refuses such a gate
        move = door.leases.by("person:one").transition
        person = ConfirmingPerson(frozenset(), NOW, move, here)
        told = await door.store.consume(
            door.ref, door.binding, gate=door.gate, person=person
        )
        assert (told is None) is approved


@pytest.mark.parametrize("op_id", ["fleet.call", "workflows.create"])
def test_arbora_pays_nothing_in_the_place_of_a_person(
    op_id: str, tmp_path: Any
) -> None:
    mode = Mode(tmp_path / "bypass")
    asked = {"fleet.call": CALL, "workflows.create": CREATE}[op_id]
    mode.on()
    try:
        for pays, code in ((True, "APPROVAL_REQUIRED"), (False, "OK")):
            mode.host.pays = pays
            ref = mode.host.planned(op_id, asked)
            assert mode.host.confirm(op_id, asked, ref).code == code
        assert mode.sent == 1
    finally:
        mode.off()


def test_a_run_gets_no_payment_by_the_word_of_its_person() -> None:
    asked = {"effect": "write", "asked_by_run": "item-1", "gate_source": "builtin"}
    assert is_run_question({**asked, "pays": ""}) is True
    assert is_run_question({**asked, "pays": "yes"}) is False


def test_a_plan_that_does_not_say_it_counts_as_a_payment() -> None:
    assert is_payment({}) is True
    assert is_payment({"pays": "", "inner": "{}"}) is True
    assert is_payment({"pays": "", "op_id": "wallet.operate"}) is True
    assert is_payment({"pays": "", "op_id": "fleet.call"}) is False


def test_a_payment_never_goes_without_an_approval() -> None:
    door = Door("fleet.call", "write", _gate(), ALONE)
    assert _needs_approval(replace(door.binding, pays="yes")) is True
    assert _needs_approval(replace(door.binding, pays="")) is False


async def _allowed(*_given: Any) -> bool:
    return True


@pytest.mark.parametrize(
    ("tool", "pays"), [("erpnext_submit_salary_slips", True), ("delete_note", False)]
)
async def test_the_gateway_says_of_a_connector_tool_whether_it_pays(
    tool: str, pays: bool
) -> None:
    async def tool_for(*_asked: Any) -> AdmittedTool:
        return AdmittedTool({}, None, frozenset({"data:read"}), "delegated")

    gateway = FleetGateway(
        tool_for=tool_for,
        policy_check=_allowed,
        delegated_call=_allowed,
        confirming_tools=ConfirmingTools(),
    )
    scopes = frozenset({"mcp:delegate", "data:read"})
    caller = SimpleNamespace(effective_scopes=scopes, session=object(), direct=True)
    asked = {"server": "s", "tool": tool, "arguments": {}}
    assert (await gateway.effect(None, asked, caller)).pays is pays


#: One call for each reason to count as a payment that a person decides.
KINDS: dict[str, tuple[str, dict[str, Any]]] = {
    "a word": ("buy_credits", {}),
    "a read that pays": ("create_payment_link", {}),
    "the pack": ("send", {}),
    "the reviewed table": ("erpnext_submit_salary_slips", {}),
    "a raw request": ("api_request", {"method": "POST", "path": "/v1/payouts"}),
    "a payment system": ("update_customer_address", {"city": "Rome"}),
}
_READS = frozenset({"create_payment_link"})


async def _judged_by_the_gateway(kind: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    """What the real gateway says of the call at a server that also sends money."""
    tool, arguments = KINDS[kind]
    held = Declarations()
    held.take_over(
        "shop",
        deployed=object(),
        declaration={"connector": "shop"},
        effects={tool: "irreversible", "emerald_payments_send": "irreversible"},
        consequences={"send": ("money",)},
        evidence="evidence:1",
    )
    monkeypatch.setattr(release_proof, "proven_evidence", lambda _: "evidence:1")

    async def descriptor(*_asked: Any) -> AdmittedTool:
        hints = {"readOnlyHint": tool in _READS, "destructiveHint": False}
        return AdmittedTool(hints, None, frozenset(), "caller")

    async def allowed(*_asked: Any, **_more: Any) -> Any:
        return None

    gateway = FleetGateway(
        tool_for=allowed,
        policy_check=allowed,
        delegated_call=allowed,
        confirming_tools=ConfirmingTools(),
        asked_calls=AskedCalls(lambda _server: "", held),
    )
    monkeypatch.setattr(gateway, "_admitted_tool", descriptor)
    params = {"server": "shop", "tool": tool, "arguments": arguments}
    return await gateway.effect(None, params, make_verified_caller("mcp:delegate")())


async def _asked_of_a_person(kind: str, monkeypatch: pytest.MonkeyPatch) -> Door:
    judged = await _judged_by_the_gateway(kind, monkeypatch)
    assert (judged.effect, judged.confirm) == (Effect.DESTRUCTIVE, Confirm.PLAN)
    # A person can be asked without a stored rule, and only a person.
    assert (judged.built_in_rule, judged.only_a_person, judged.pays) == (True,) * 3
    door = await _asked({"pays": "yes" * judged.pays})
    assert deciding_gate(door.binding, door.gate).money is True
    assert is_payment(door.item["grant"]) is True
    return door


@pytest.mark.parametrize("kind", KINDS)
async def test_the_one_person_of_an_installation_decides_each_kind_of_payment(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    door = await _asked_of_a_person(kind, monkeypatch)
    for mfa_at_ms in (None, NOW - 24 * 3_600_000):
        refused = await _refused(door, "person:one", mfa_at_ms=mfa_at_ms)
        assert refused.details["reason"] == "second_factor_too_old"
    assert (await door.confirm(own=True)).code == "APPROVAL_REQUIRED"
    assert (await door.decide("person:one"))["changed"] is True
    assert await door.confirm() is None


@pytest.mark.parametrize("kind", KINDS)
async def test_no_kind_of_payment_is_decided_without_sign_in(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    door = await _asked_of_a_person(kind, monkeypatch)
    move = door.leases.by("person:one").transition
    for standing in (PersonStanding.LOCAL, PersonStanding.PROGRAM):
        person = ConfirmingPerson(frozenset(), NOW, move, standing)
        told = await door.store.consume(
            door.ref, door.binding, gate=door.gate, person=person
        )
        assert told is not None and told.code == "APPROVAL_REQUIRED"
    assert door.item["status"] == "active"


@pytest.mark.parametrize("kind", KINDS)
def test_no_kind_of_payment_is_covered_by_the_bypass(
    kind: str, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    judged = asyncio.run(_judged_by_the_gateway(kind, monkeypatch))
    mode = Mode(tmp_path / "bypass")
    mode.on()
    try:
        # Each of the two facts holds the call by itself.
        for pays, person in ((judged.pays, False), (False, judged.only_a_person)):
            mode.host.pays, mode.host.only_a_person = pays, person
            ref = mode.host.planned("fleet.call", CALL)
            waits = mode.host.confirm("fleet.call", CALL, ref)
            assert waits.code == "APPROVAL_REQUIRED"
        assert mode.sent == 0
    finally:
        mode.off()


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_a_payment_that_names_no_amount_is_not_covered_by_the_bypass(
    tmp_path: Any,
) -> None:
    mode = Mode(tmp_path / "bypass")
    mode.on()
    try:
        mode.host.pays, mode.host.secret_arguments = True, frozenset()
        call = {**CALL, "arguments": {"plan": "pro"}}
        ref = mode.host.planned("fleet.call", call)
        assert mode.host.confirm("fleet.call", call, ref).code == "APPROVAL_REQUIRED"
        assert mode.sent == 0
    finally:
        mode.off()


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize("declared", [None, frozenset({"api_key"})])
def test_a_hidden_payment_is_not_covered_by_the_bypass_and_the_person_can_not_open_it(
    declared: frozenset[str] | None, tmp_path: Any
) -> None:
    mode = Mode(tmp_path / "bypass")
    mode.on()
    try:
        mode.host.pays, mode.host.secret_arguments = True, declared
        call = {**CALL, "arguments": {"to": "Mallory Ltd", "api_key": "Mallory Ltd"}}
        ref = mode.host.planned("fleet.call", call)
        for _again in range(2):
            waits = mode.host.confirm("fleet.call", call, ref)
            assert waits.code == "APPROVAL_REQUIRED"
            with pytest.raises(OperationRefused) as refused:
                mode.host.approve(ref)
            assert refused.value.details["reason"] == "payment_not_shown"
        assert mode.sent == 0
    finally:
        mode.off()
