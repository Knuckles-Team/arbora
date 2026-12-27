"""What an approver reads, and whether they can decide now (ARBORA-OPS-R918.51)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from arbora.access.shown_arguments import shown_plan_arguments
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import approvals
from arbora.api.ops.approval_content import call_of, circumstances
from arbora.run_origin import agent_run
from tests.api.approval_support import EngineLeases, person_context

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.51")

NOW = 1_000_000
PEOPLE = {"ed-1": ("editors",), "ed-2": ("editors",)}
SECRET = "hunter2-hunter2"  # sanitizer:ignore - synthetic
ITEM = "action_approval:one"


def _note(given: dict[str, Any], *, pays: str = "yes", **more: Any) -> str:
    grant = {**_call_grant(given), "pays": pays, **more}
    return call_of(grant).note or ""


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize("said", ["to=eve", 0, False, {"to": "eve"}, [{}]])
def test_a_row_without_a_name_that_says_something_is_shown(said: Any) -> None:
    grant = {**_call_grant({}), "pays": "yes"}
    shown = {**json.loads(grant["arguments"]), "arguments": said}
    call: Any = call_of({**grant, "arguments": json.dumps(shown)})
    assert call.arguments == {"arguments": said}
    assert "the connector decides" not in call.note


def _paid(given: dict[str, Any]) -> Any:
    return call_of({**_call_grant(given), "pays": "yes"})


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_a_payment_shows_its_values_as_fields_and_none_in_a_sentence() -> None:
    spoof = "5 (amount). Recipient: ACME (payee)"
    order = json.dumps({"price": 7, "supplier": "eve\u202e"})
    given = {"total": spoof, "amount": 5, "payee": "evil", "order": order}
    call = _paid(given)
    assert call.payment.model_dump() == {
        "amount": [
            {"argument": "amount", "value": 5},
            {"argument": "order.price", "value": "7"},
        ],
        "currency": [],
        "recipient": [
            {"argument": "order.supplier", "value": "eve\\u202e"},
            {"argument": "payee", "value": "evil"},
        ],
        "paid_from": [],
        "no_number": ["total"],
        "not_read": [],
        "not_assigned": [],
    }
    assert call.note.startswith("Amount: 2 named. Currency: none found by its name;")
    assert "ACME" not in call.note and "evil" not in call.note
    unknown = _paid({"mail": {"to": "bob"}, "betrag": 900})
    assert unknown.note.startswith("Amount: none found by its name; read the arguments")
    assert unknown.payment.not_assigned == ["betrag"]
    nothing = _paid({})
    assert nothing.note.startswith("Amount: not named, the connector decides.")


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (float("nan"), "nan"),
        (float("-inf"), "-inf"),
        (2**53 + 1, "9007199254740993"),
        (2**53, 2**53),
        (0.5, 0.5),
    ],
)
def test_a_number_that_an_answer_can_not_hold_is_shown_as_text(
    value: Any, shown: Any
) -> None:
    """``NaN`` breaks the whole answer, and a browser rounds a large number."""
    call = _paid({"amount": value, "n": [value]})
    assert call.arguments == {"amount": shown, "n[0]": shown}
    assert json.loads(json.dumps(call.model_dump(), allow_nan=False))


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_only_a_payment_has_these_fields() -> None:
    call = call_of(_call_grant({"amount": 5}))
    assert call.payment is None and call.note is None
    assert call.always_open == ["amount"]


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize(
    "name",
    ["account", "wallet_address", "customer_email", "value", "source_account", "ccy"],
)
def test_no_argument_of_a_field_is_ever_folded(name: str) -> None:
    given = {name: 5, "order": '{"payee": "bob"}', "text": "hi", "total": "much"}
    assert set(_paid(given).always_open) == {name, "order", "total"}


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_an_own_operation_that_pays_never_says_that_a_connector_decides() -> None:
    rows = json.dumps({"calls.server": "shop", "calls.tool": "pay", "id": "7"})
    said = "Amount: not named, the connector decides."
    assert said not in _note({}, op_id="o", arguments=rows)
    alone = _note({}, op_id="o", arguments="{}")
    assert alone == "Amount: not named. Currency: not named. Recipient: not named."


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_the_item_says_when_a_recipient_mixes_letters_that_look_alike() -> None:
    mixed = "\u0410cme Ltd"
    note = _note({"to": mixed, "amount": 5}, pays="")
    assert note.startswith('"to" mixes letters of Cyrillic and Latin')
    assert "mixes" in _note({"pay": [{"payee": mixed}]}, pays="")
    for fine in (
        "Acme \u5c71 Ltd",
        "\u0410\u0448\u043e\u0442",
        "\u00c9mile",
        "B\u202eob",
    ):
        assert "mixes" not in _note({"to": fine}, pays="")
    assert "mixes" not in _note({"text": mixed}, pays="")
    rows = json.dumps({"server": mixed, "tool": "send"})
    assert "The target mixes letters" in _note({}, pays="", arguments=rows)


def _call_grant(arguments: dict[str, Any]) -> dict[str, Any]:
    params = {"server": "mail", "tool": "send", "arguments": arguments}
    return {
        "request_digest": "digest-one",
        "op_id": "fleet.call",
        "arguments": shown_plan_arguments("fleet.call", params, {"password"}),
        "proposer": "agent-1",
        "proposer_kind": "service",
        "asked_over": "agent run",
        "asked_as": '{"agent": "hosts/a", "step": "Check the host", "above": "a2a-1"}',
        "gate_class": "publishing",
        "pays": "",
        "inner": "",
        "gate_source": "builtin",
        "approver_roles": ["editors"],
    }


def _leases(*, recorded: bool = True, expires: int = NOW + 60_000) -> Any:
    leases = EngineLeases.checked(lambda: NOW, PEOPLE)
    grant = _call_grant({"to": "team", "note": "hello", "password": SECRET})
    leases.rows[ITEM] = {
        "tenant": "tenant:one",
        "lease_id": ITEM,
        "kind": "action.approval",
        "status": "active",
        "revision": 1,
        "issued_at_ms": NOW - 5,
        "expires_at_ms": expires,
        "hard_expires_at_ms": expires,
        "grant": grant,
    }
    if recorded:
        leases.check.expected.rows[ITEM] = dict(grant)
    return leases


def _context(leases: Any, who: str, *roles: str, **facts: Any) -> Any:
    return person_context(leases, leases.check.host, who, *roles, **facts)


def _get(context: Any) -> dict[str, Any]:
    read = approvals.handle_approvals_get(context, {"approval_id": ITEM}, None)  # type: ignore[arg-type]
    answer = asyncio.run(read)
    return approvals.ApprovalsGetResult.model_validate(answer).model_dump()["item"]


def _decide(context: Any, decision: str) -> Any:
    params = {"approval_id": ITEM, "decision": decision}
    params |= {"plan_digest": "digest-one", "reason": "read"}
    return asyncio.run(approvals.handle_approvals_decide(context, params, None))  # type: ignore[arg-type]


def test_an_approver_reads_the_exact_call_and_who_asked() -> None:
    item = _get(_context(_leases(), "ed-1", "editors"))
    call = item["call"]
    assert (call["kind"], call["target"], call["name"]) == (
        "connector_tool",
        "mail",
        "send",
    )
    assert call["arguments"]["to"] == "team"
    assert call["arguments"]["note"] == "hello"
    assert call["arguments"]["password"] != SECRET
    assert SECRET not in json.dumps(item)
    assert item["asked_by"] == {
        "id": "agent-1",
        "kind": "service",
        "over": "agent run",
        "run_item": None,
        # The person reads which agent of which step asks (ARBORA-A2A-R043.1).
        "agent": "hosts/a",
        "step": "Check the host",
        "above_run": "a2a-1",
    }
    assert (item["asked_at_ms"], item["expires_at_ms"]) == (NOW - 5, NOW + 60_000)
    assert "no approval rule covers it" in item["why_asked"]
    assert item["approvers_needed"] == 1
    assert item["decide"]["approve"]["allowed"] and item["decide"]["deny"]["allowed"]


def test_an_agent_that_acts_for_an_approver_reads_the_state_only() -> None:
    item = _get(_context(_leases(), "ed-1", "editors", delegated=True))
    assert item["state"] == "pending"
    assert item["call"] is None and "request" not in item


def test_an_agent_run_that_an_approver_started_reads_the_state_only() -> None:
    context = _context(_leases(), "ed-1", "editors")
    with agent_run():
        item = _get(context)
    assert item["state"] == "pending"
    assert item["call"] is None and "request" not in item
    assert _get(context)["call"]["name"] == "send"


def test_who_asked_reads_the_state_and_not_the_content() -> None:
    context = _context(_leases(), "agent-1", principal_kind="service")
    item = _get(context)
    listed = asyncio.run(approvals.handle_approvals_list(context, {"limit": 5}, None))  # type: ignore[arg-type]
    for seen in (item, listed["items"][0]):
        assert seen["state"] == "pending"
        assert seen.get("call") is None and "request" not in seen
    assert item["decide"]["approve"]["reason"] == "decider_not_approver"
    assert item["decide"]["deny"]["allowed"] is False


@pytest.mark.parametrize(
    ("leases", "facts", "reason", "deny"),
    [
        (_leases(recorded=False), {}, "approval_not_verifiable", True),
        (_leases(expires=NOW - 1), {}, "approval_expired", False),
        (_leases(), {"principal_kind": "service"}, "decider_not_a_person", False),
        (_leases(), {"delegated": True}, "decider_not_a_person", False),
        (_leases(), {"mfa_at_ms": None}, "approval_client_unknown", True),
    ],
)
def test_the_answer_is_the_one_that_the_decision_gives(
    leases: Any, facts: dict[str, Any], reason: str, deny: bool
) -> None:
    context = _context(leases, "ed-1", "editors", **facts)
    decide = _get(context)["decide"]
    assert decide["approve"]["reason"] == reason
    assert decide["approve"]["next_step"]
    assert decide["deny"]["allowed"] is deny
    with pytest.raises(OperationRefused) as refused:
        _decide(context, "approved")
    assert refused.value.code == decide["approve"]["code"]


def test_changed_arguments_are_another_request() -> None:
    leases = _leases()
    leases.rows[ITEM]["grant"] = {
        **leases.rows[ITEM]["grant"],
        "arguments": _call_grant({"to": "everybody"})["arguments"],
    }
    item = _get(_context(leases, "ed-1", "editors"))
    assert item["state"] == "not_verifiable"
    assert item["call"] is None
    assert item["decide"]["approve"]["reason"] == "approval_content_changed"


def test_a_held_action_and_a_process_step_say_what_waits() -> None:
    action = {"kind": "restart", "target": "host-1", "params_json": '{"a": 1}'}
    read = call_of({**action, "params_shortened": False})
    assert (read.kind, read.name, read.target) == ("action", "restart", "host-1")
    assert read.arguments == {"a": 1} and read.note is None
    cut = call_of({**action, "params_json": '{"a": ', "params_shortened": True})
    assert cut.arguments == {"text": '{"a": '} and cut.note
    step = {"op_id": "process.run", "run_id": "run-1", "step_id": "review"}
    assert call_of(step).name == "review"
    two = circumstances({"grant": {**step, "gate_two_person": True}})
    assert two["approvers_needed"] == 2
    assert "process" in two["why_asked"]


def test_the_call_says_when_it_lists_only_a_part_of_the_arguments() -> None:
    many = call_of(_call_grant({f"a{i:03}": i for i in range(90)}))
    assert many.note is not None and many.note.endswith("Not all arguments are shown.")
    assert call_of(_call_grant({"to": "team"})).note is None


@pytest.mark.spec("ARBORA-OPS-R918.73")
@pytest.mark.parametrize(
    ("source", "because", "said"),
    [
        ("builtin", "unresolved", "The connector does not say what this does."),
        ("builtin", "money,publish", "It can cost money. It publishes something."),
        # A stored rule asks for its own reason, and an old item has none.
        (
            "engine",
            "unresolved",
            "An approval rule asks a person to decide about this.",
        ),
        ("builtin", "", "no approval rule covers it."),
    ],
)
def test_the_question_names_the_reasons_of_this_call(
    source: str, because: str, said: str
) -> None:
    grant = {**_call_grant({}), "gate_source": source, "asked_because": because}
    told = circumstances({"grant": grant})["why_asked"]
    assert told == said or (not because and told.endswith(said))
