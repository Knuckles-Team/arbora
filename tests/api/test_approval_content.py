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


OPEN = "not named, mail decides."


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({"plan": "pro"}, f"Amount: {OPEN} Recipient: {OPEN}"),
        ({"plan": "pro", "amount": ""}, f"Amount: {OPEN} Recipient: {OPEN}"),
        ({"amount": 0, "valid_to": "2027"}, f"Amount: 0 (amount). Recipient: {OPEN}"),
        ({"to": "bob", "sum": None}, f"Amount: {OPEN} Recipient: bob (to)."),
        (
            {"pay": [{"unitPrice": 5, "payTo": "bob"}]},
            "Amount: 5 (pay[0].unitPrice). Recipient: bob (pay[0].payTo).",
        ),
        (
            {"body": '{"total": 5, "wallet": "bob"}'},
            "Amount: 5 (body.total). Recipient: bob (body.wallet).",
        ),
        (
            {"amount": 1, "to": [f"{i}" * 90 for i in range(5)]},
            f"Amount: 1 (amount). Recipient: {'0' * 80} (to[0]), {'1' * 80} (to[1]), "
            f"{'2' * 80} (to[2]), 2 more.",
        ),
        ({f"a{i}": i for i in range(70)}, "Amount: not shown. Recipient: not shown."),
    ],
)
def test_the_item_says_first_what_a_payment_costs_and_who_gets_it(
    arguments: dict[str, Any], said: str
) -> None:
    assert _note(arguments).startswith(said)
    assert "Amount" not in _note(arguments, pays="")


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_the_item_names_the_arguments_of_a_payment() -> None:
    call = call_of({**_call_grant({"amount": 5, "plan": "pro"}), "pays": "yes"})
    assert call.payment == {"amount": {"amount": 5}, "recipient": {}}
    assert call_of(_call_grant({"amount": 5})).payment is None


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_an_own_operation_that_pays_says_who_decides_only_when_it_calls_one() -> None:
    rows = json.dumps({"calls.server": "shop", "calls.tool": "pay", "id": "7"})
    assert "Amount: not named, shop decides" in _note({}, op_id="o", arguments=rows)
    alone = _note({}, op_id="o", arguments=json.dumps({"id": "7"}))
    assert alone == "Amount: not named. Recipient: not named."


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_the_item_says_when_a_recipient_mixes_letters_that_look_alike() -> None:
    mixed = "\u0410cme Ltd"
    note = _note({"to": mixed, "amount": 5}, pays="")
    assert note.startswith("to mixes letters of Cyrillic and Latin")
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
