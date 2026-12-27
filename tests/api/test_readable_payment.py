"""Nobody approves a payment of which a value is hidden, by any way (ARBORA-OPS-R918.12.4)."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from fastapi import Request

from arbora.access.approval_refusal import ApprovalRefusal
from arbora.access.shown_names import SHOWN_NAMES
from arbora.access.shown_payment import require_readable_payment
from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.http.routes import _json_body_params
from arbora.api.invoke.plan import bind_plan
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops import approvals
from arbora.api.ops.approval_content import call_of
from arbora.api.ops.registry_factory import get_registry
from tests.access.test_shown_arguments import CALLER
from tests.api._served_pair import serve_both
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

KEY_IN_TEXT = json.dumps({"api_key": "k-123456"})
KEY_IN_LONG_TEXT = json.dumps({"note": "x " * 5_000, "api_key": "k-123456"})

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
    "a very long note": ({**PAID, "note": "x" * 8_193}, set()),
    "long notes together": (
        {**PAID, **{f"n{i}": "x" * 8_000 for i in range(7)}},
        set(),
    ),
    "a wallet token without a word": ({**PAID, "wallet_token": "w-77"}, set()),
    "a long name": ({**PAID, "x" * 501: "1"}, set()),
    "too many arguments": ({**PAID, **{f"z{i}": i for i in range(260)}}, set()),
    "nothing is declared": (PAID, None),
}
READABLE: dict[str, Given] = {
    "everything can be read": (PAID, set()),
    "a long prompt": ({**PAID, "prompt": "x" * 8_192}, set()),
    "many arguments": ({**PAID, **{f"a{i}": i for i in range(250)}}, set()),
    "a real key": ({**PAID, "api_key": "k-123456"}, {"api_key"}),
    "a real key in a free body": (
        {"params_json": {**PAID, "api_key": "k-123456"}},
        {"api_key"},
    ),
    "a real key in each entry": (
        {"pay": [{**PAID, "auth": {"access_token": "k-123456"}}]},
        {"pay.auth.access_token"},
    ),
}


@dataclasses.dataclass(frozen=True)
class _Tool:
    """What the pipeline knows of ``bank/send_payment``."""

    secret_arguments: frozenset[str] | None
    plain_arguments: frozenset[str] = frozenset()
    id: str = "fleet.call"
    fixed_values: frozenset[Any] = frozenset()
    only_a_person: bool = False
    pays: bool = True
    asked_because: str = ""
    own_thing: None = None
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


async def test_what_is_left_out_is_named_before_a_text_with_a_secret() -> None:
    many = {f"z{i}": i for i in range(260)}
    door = await _paying(({"order": "to=bob", **PAID, **many}, {"order.key"}))
    refused = await _refused(door, "person:one", mfa_at_ms=NOW)
    assert "more than an approval can show" in refused.details["next_step"]
    assert "as an object" not in refused.details["next_step"]


@pytest.mark.parametrize(
    ("more", "declared", "said"),
    [
        ({"order": "to=bob"}, "order.key", True),
        ({"order": ["to=bob"]}, "order.key", True),
        ({"params_json": "to=bob"}, "key", True),
        ({"params_json": '{"key": "a", "key": "b"}'}, "key", True),
        ({"order": KEY_IN_TEXT}, "order.api_key", True),
        ({"order": KEY_IN_LONG_TEXT}, "order.api_key", False),
        ({"params_json": KEY_IN_TEXT}, "", False),
        ({"wallet": "abc"}, "wallet", False),
    ],
)
async def test_a_text_with_a_secret_somewhere_is_asked_for_as_an_object(
    more: dict[str, Any], declared: str, said: bool
) -> None:
    door = await _paying(({**PAID, **more}, {declared} - {""}))
    refused = await _refused(door, "person:one", mfa_at_ms=NOW)
    step = refused.details["next_step"]
    assert "so nobody can see everything" in step
    assert ("send this argument as an object, not as a text" in step) is said


@pytest.mark.parametrize(
    ("more", "said"),
    [
        (
            {"note": "x" * 8_300},
            "arguments.note is too long (7800 characters are missing, 8192 can be shown)",
        ),
        (
            {f"n{i}": "\u00e9" * 8_000 for i in range(4)},
            "more than the 49152 bytes that can be shown; the largest is "
            '"arguments.n0" with 8000 characters',
        ),
        ({f"z{i}": i for i in range(260)}, "can show (9 more)"),
    ],
)
async def test_the_refusal_says_what_is_too_long(
    more: dict[str, Any], said: str
) -> None:
    door = await _paying(({**PAID, **more}, set()))
    refused = await _refused(door, "person:one", mfa_at_ms=NOW)
    assert said in refused.details["next_step"]


def test_the_start_of_a_payment_says_who_gets_how_much() -> None:
    """Also when so much stands beside it that the item is shortened."""
    for size in (10, 8_000):
        many = {f"a{i}": "x" * size for i in range(100)}
        rows = json.loads(_facts(({**many, **PAID}, set()))["arguments"])
        first = ["arguments.amount", "arguments.currency", "arguments.to"]
        assert list(rows)[:5] == ["server", "tool", *first]
        call = call_of({**_facts((PAID, set())), "op_id": "fleet.call"})
        assert call.always_open == ["amount", "currency", "to"]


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


async def _over_http(door: Door, op: Any, handler: Any, params: dict[str, Any]) -> Any:
    """The answer of the served route, with the caller that ``door`` knows."""
    ctx = person_context(door.leases, door.check.host, "person:one", ROLE, tenant="t1")

    async def handle(_op: Any, arguments: Any, _execution: Any) -> Any:
        return await handler(ctx, arguments, op)

    headers = {"Idempotency-Key": "k-1"}
    answer, _mcp, _caller = await serve_both(
        op, handle, params, scopes=op.scopes, headers=headers
    )
    assert answer.status_code == 200, answer.text
    return answer.json()["result"]


async def test_a_payment_with_no_number_in_it_is_read_and_denied_over_http() -> None:
    order = '{"amount": NaN, "total": 1e400}'
    door = await _paying(({**PAID, "fee": 2**60, "order": order}, set()))
    asked = {"approval_id": approval_id_for(door.ref)}
    get = next(op for op in get_registry() if op.id == "approvals.get")
    read = await _over_http(door, get, approvals.handle_approvals_get, asked)
    call = read["item"]["call"]
    assert (
        call["arguments"]["fee"] == str(2**60) and call["arguments"]["order"] == order
    )
    assert call["payment"]["not_read"] == ["order"]
    assert call["payment"]["not_assigned"] == ["fee"]
    params = {**asked, "decision": "denied", "plan_digest": "d", "reason": "no"}
    done = await _over_http(door, DECIDE, approvals.handle_approvals_decide, params)
    assert done["changed"] is True


@pytest.mark.parametrize("number", ["NaN", "-Infinity", "1e400"])
async def test_a_request_with_no_number_in_it_is_refused_at_the_door(
    number: str,
) -> None:
    body = f'{{"approval_id": "a", "n": [{number}]}}'.encode()
    with pytest.raises(ValueError, match="is no number that can be passed on"):
        await _json_body_params(_posted(body))
    fine = await _json_body_params(_posted(body.replace(number.encode(), b"1.5")))
    assert fine["n"] == [1.5]


def _posted(body: bytes) -> Request:
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    kind = [(b"content-type", b"application/json")]
    return Request({"type": "http", "method": "POST", "headers": kind}, receive)
