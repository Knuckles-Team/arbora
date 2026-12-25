"""One judgement of what pays, at every place that treats money apart (R918.61).

A payment of a connector is an ordinary connector call by its operation. Each test asks for
one that a stored rule covers; without a rule it is refused anyway.
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.inner_calls import is_payment
from arbora.api.invoke.plan import (
    ConfirmingPerson,
    PersonStanding,
    _needs_approval,
    deciding_gate,
    is_run_question,
)
from arbora.fleet.gateway_ops import AdmittedTool, ConfirmingTools, FleetGateway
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

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.61")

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


@pytest.mark.parametrize("kind", PAYS)
async def test_what_an_agent_asked_for_pays_only_with_a_second_factor(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = SimpleNamespace(actor=SimpleNamespace(person_id="person:one"))
    page = {"credential_kind": "bearer", "client": "page", "mfa_at_ms": None}
    door = await _asked(PAYS[kind], asked_over="agent run")
    monkeypatch.setattr(door.check.authority, "_provider", "idp")
    monkeypatch.setattr(door.check.authority, "_clients", frozenset({"page"}))
    refused = await _refused(door, "person:one", session=known, **page)
    assert refused.details["reason"] == "second_factor_too_old"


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
