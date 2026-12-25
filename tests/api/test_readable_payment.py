"""Nobody approves a payment of which a value is hidden, by any way (ARBORA-OPS-R918.12.4)."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest

from arbora.access.approval_refusal import ApprovalRefusal
from arbora.access.shown_names import SHOWN_NAMES
from arbora.access.shown_payment import require_readable_payment
from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.invoke.plan import approval_id_for, bind_plan
from arbora.api.ops import approvals
from arbora.api.ops.registry_factory import get_registry
from tests.access.test_shown_arguments import CALLER
from tests.api.approval_support import person_context
from tests.api.test_single_person_approvals import (
    ALONE,
    NOW,
    ROLE,
    TWO,
    Door,
    _gate,
    _refused,
    _signed_in_for,
)
from tests.api.test_single_person_approvals import _binding as _plan

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.12.4")

IBAN = "DE89370400440532013000"
PAID = {"amount": "5000", "to": "Mallory Ltd", "currency": "EUR"}

DECIDE = next(op for op in get_registry() if op.id == "approvals.decide")

type Given = tuple[dict[str, Any], set[str] | None]

HIDDEN: dict[str, Given] = {
    "the payee again as the key": ({**PAID, "api_key": "Mallory Ltd"}, {"api_key"}),
    "an account again as the key": (
        {**PAID, "to": IBAN, "api_key": IBAN},
        {"api_key"},
    ),
    "both in a list": (
        {**PAID, "to": IBAN, "api_key": ["5000", IBAN]},
        {"api_key"},
    ),
    "a part of the payee": ({**PAID, "api_key": "Mallory"}, {"api_key"}),
    "a payee declared secret": (PAID, {"to"}),
    "a payee token declared secret": ({**PAID, "payee_token": "bob"}, {"payee_token"}),
    "a payee token by its name": ({**PAID, "payee_token": "bob"}, set()),
    "a coin named token": ({**PAID, "token": "USDC"}, {"token"}),
    "a coin named token by its name": ({**PAID, "token": "USDC"}, set()),
    "an address with a token": (
        {**PAID, "url": "https://pay.example/x?token=bob-1234567"},
        set(),
    ),
    "a key that is not declared": ({**PAID, "api_key": "abc"}, set()),
    "a group under the key": ({**PAID, "password": {"to": "bob"}}, {"password"}),
    "a key below the payee": (
        {**PAID, "payee": {"api_key": "bob"}},
        {"payee.api_key"},
    ),
    "the payee as a name": (
        {"amount": "5", "pay Mallory now": "1", "api_key": "Mallory"},
        {"api_key"},
    ),
    "a long note": ({**PAID, "note": "x" * 501}, set()),
    "a long name": ({**PAID, "x" * 501: "1"}, set()),
    "too many arguments": ({**PAID, **{f"a{i}": i for i in range(70)}}, set()),
    "nothing is declared": (PAID, None),
}
READABLE: dict[str, Given] = {
    "everything can be read": (PAID, set()),
    "a real key": ({**PAID, "api_key": "k-123456"}, {"api_key"}),
    "a real key in each entry": (
        {"pay": [{**PAID, "auth": {"access_token": "k-123456"}}]},
        {"pay.auth.access_token"},
    ),
}


@dataclasses.dataclass(frozen=True)
class _Tool:
    """What the pipeline knows of ``bank/send_payment``."""

    secret_arguments: frozenset[str] | None
    id: str = "fleet.call"
    fixed_values: frozenset[Any] = frozenset()
    only_a_person: bool = False
    pays: bool = True
    definition: str = ""
    effect: Any = dataclasses.field(default_factory=lambda: _Named("destructive"))
    confirm: Any = dataclasses.field(default_factory=lambda: _Named("plan"))


@dataclasses.dataclass(frozen=True)
class _Named:
    value: str


def _facts(given: Given) -> dict[str, str]:
    """What the plan of this call records for the person who approves it."""
    arguments, declared = given
    tool = _Tool(None if declared is None else frozenset(declared))
    params = {"server": "bank", "tool": "send_payment", "arguments": arguments}
    bound = bind_plan(tool, params, CALLER, "g")
    names = ("arguments", "declared_secrets", "pays")
    return {name: getattr(bound, name) for name in names}


async def _paying(given: Given, people: Any = ALONE) -> Door:
    door = Door("fleet.call", "destructive", _gate(), people)
    door.binding = dataclasses.replace(
        _plan("fleet.call", "destructive"), **_facts(given)
    )
    return await door.propose()


def _on_the_page(door: Door) -> dict[str, Any]:
    facts = _signed_in_for(approval_id_for(door.ref))
    strong = dataclasses.replace(facts["confirmation"], second_factor=True)
    return {**facts, "confirmation": strong}


def _here(_door: Door) -> dict[str, Any]:
    """arbora's own sign-in with its second factor."""
    return {"mfa_at_ms": NOW}


WAYS = {"page": _on_the_page, "own second factor": _here}


@pytest.fixture(autouse=True)
def second_factor_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARBORA_CONFIRM_ACR", "mfa")


@pytest.mark.parametrize("way", WAYS.values(), ids=WAYS)
@pytest.mark.parametrize("given", HIDDEN.values(), ids=HIDDEN)
async def test_a_payment_with_a_hidden_value_stays_closed(
    given: Given, way: Any
) -> None:
    door = await _paying(given)
    refused = await _refused(door, "person:one", **way(door))
    assert refused.details["reason"] == "payment_not_shown"
    assert "nobody can see everything" in refused.details["next_step"]
    assert "console_url" not in refused.details


@pytest.mark.parametrize("way", WAYS.values(), ids=WAYS)
@pytest.mark.parametrize("given", READABLE.values(), ids=READABLE)
async def test_a_payment_that_can_be_read_is_approved(given: Given, way: Any) -> None:
    door = await _paying(given)
    ctx = person_context(
        door.leases,
        door.check.host,
        "person:one",
        ROLE,
        **{"tenant": "t1", **way(door)},
    )
    params = {"approval_id": approval_id_for(door.ref), "decision": "approved"}
    params |= {"plan_digest": "d", "reason": "ok"}
    answer = await approvals.handle_approvals_decide(ctx, params, DECIDE)
    assert answer["changed"] is True
    assert await door.confirm() is None


async def test_a_connector_that_declares_nothing_is_named_as_what_to_update() -> None:
    door = await _paying(HIDDEN["nothing is declared"])
    said = (await _refused(door, "person:one", mfa_at_ms=NOW)).details["next_step"]
    assert (
        "The connector bank does not say" in said
        and "values that can be read" not in said
    )
    door = await _paying(({**PAID, "api_key": "Mallory"}, set()))
    said = (await _refused(door, "person:one", mfa_at_ms=NOW)).details["next_step"]
    assert "Update the connector" not in said and "values that can be read" in said


async def test_another_approver_can_not_open_it_either_but_can_refuse_it() -> None:
    door = await _paying(HIDDEN["the payee again as the key"], TWO)
    refused = await _refused(door, "person:two", mfa_at_ms=NOW)
    assert refused.details["reason"] == "payment_not_shown"
    assert refused.details["next_step"].startswith("arguments.to is hidden")
    assert (await door.decide("person:two", "denied"))["changed"] is True


async def test_a_decision_of_before_does_not_count_for_a_hidden_payment() -> None:
    """A decision that is there already is judged again where it is used."""
    door = await _paying(READABLE["everything can be read"], TWO)
    await door.decide("person:two")
    hidden = _facts(HIDDEN["a payee declared secret"])
    grant = {**door.item["grant"], **hidden}
    with pytest.raises(ApprovalRefusal) as refused:
        await door.check.authority._admit(
            "t1", "person:two", grant, _money(), _way(), NOW
        )
    assert refused.value.reason == "payment_not_shown"


def _money() -> Any:
    from arbora.access.approval_decision import Gate

    return Gate(frozenset({ROLE}), money=True)


def _way() -> Any:
    from arbora.access.approval_decision import Way

    return Way(here=True, mfa_at_ms=NOW)


@pytest.mark.parametrize("arguments", [None, "", "no json", "[]"])
def test_a_payment_that_says_nothing_is_closed(arguments: Any) -> None:
    with pytest.raises(ApprovalRefusal, match="payment_not_shown"):
        require_readable_payment({"arguments": arguments})


def test_an_own_payment_never_asks_for_a_connector_update() -> None:
    rows = json.dumps({"amount": "[NOT_SHOWN]"})
    with pytest.raises(ApprovalRefusal) as refused:
        require_readable_payment({"arguments": rows})
    assert "values that can be read" in refused.value.next_step


def test_the_refusal_shows_a_name_without_hidden_signs() -> None:
    rows = json.dumps({"arguments.\u202eto": "[REDACTED_SECRET] text"})
    with pytest.raises(ApprovalRefusal) as refused:
        require_readable_payment({"arguments": rows})
    assert "arguments.\\u202eto is hidden" in refused.value.next_step


@pytest.mark.parametrize("op_id", sorted(MONEY_OPERATIONS))
def test_every_argument_of_an_own_payment_is_shown(op_id: str) -> None:
    """One that is not shown would close the operation for everybody."""
    op = get_registry().get(op_id)
    assert op is not None and isinstance(op.params, type)
    in_the_plan = set(op.params.model_fields) - set(op.envelope)
    assert in_the_plan == SHOWN_NAMES[op_id]
