"""Which connector calls the bypass never covers (ARBORA-OPS-R918.29)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet import asked_calls
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations
from arbora.fleet.server_class import ServerClass

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

OWN = "notes"


TOOLS = (
    "delete_note",
    "keycloak_create_user",
    "github_add_collaborator",
    "craft_suite_stripe_create_checkout_session_json_handler",
    "erpnext_run_document_method",
    "erpnext_submit_document",
    "emerald_submit_order",
)


def _declared(
    capabilities: Any = (), *, admitted: bool = True, effects: Any = None
) -> Declarations:
    held = Declarations()
    held.remember_tool_effects(OWN, effects or dict.fromkeys(TOOLS, "irreversible"))
    held.remember(OWN, {"connector": OWN, "capabilities": list(capabilities)})
    if admitted:
        held.remember_deployed(OWN, object())
    return held


def _asks(
    tool: str = "delete_note",
    *,
    destroys: Any = True,
    held: Any = None,
    level: str = "",
    arguments: Any = None,
) -> bool:
    calls = AskedCalls(lambda _: level, held or _declared())
    return calls.only_a_person(OWN, tool, destroys, arguments)


@pytest.mark.parametrize("destroys", [True, False])
def test_an_own_connector_that_says_what_its_tool_does_is_covered(
    destroys: bool,
) -> None:
    assert _asks(destroys=destroys) is False
    # A tool that changes rights is covered as well; it is no payment.
    assert _asks("keycloak_create_user", destroys=destroys) is False


@pytest.mark.parametrize(
    "case",
    [
        {"destroys": None},
        # A tool that changes rights and does not say what it does.
        {"tool": "github_add_collaborator", "destroys": None},
        {"held": _declared(admitted=False)},
        {"held": Declarations()},
        {"level": "all"},
        {"level": "changes"},
        {"tool": "craft_suite_stripe_create_checkout_session_json_handler"},
        {"tool": "erpnext_run_document_method"},
        {"tool": "erpnext_submit_document"},
        {"tool": "emerald_submit_order"},
        {"held": _declared([{"tool": "delete_note", "id": "payment.send"}])},
        {"held": _declared([{"tool": "delete_note", "id": "not.known"}])},
        # The running server says what it does, and the accepted pack does not name it.
        {"tool": "added_later"},
        {"held": _declared(effects={"delete_note": "read_only"})},
    ],
)
def test_every_other_call_waits_for_a_person(case: dict[str, Any]) -> None:
    assert _asks(**case) is True


@pytest.mark.parametrize("kind", [ServerClass.EXTERNAL, ServerClass.PENDING])
def test_a_server_that_is_no_own_connector_waits(
    kind: ServerClass, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = SimpleNamespace(server_class=kind)
    monkeypatch.setattr(asked_calls, "policy_for", lambda _server: policy)
    assert _asks() is True


def test_a_gateway_without_declarations_leaves_nothing_to_the_bypass() -> None:
    assert AskedCalls(lambda _: "", None).only_a_person(OWN, "delete_note", True, {})


def _money_tools() -> list[str]:
    from arbora.api.domain.finance import released_money_tools

    return sorted(released_money_tools._RELEASED)


@pytest.mark.parametrize("tool", _money_tools())
def test_no_tool_of_the_money_list_is_left_to_the_bypass(tool: str) -> None:
    """No connector declares money to its library yet, so this list stands alone."""
    held = _declared(effects={tool: "irreversible"})
    for destroys in (True, False):
        assert _asks(tool, held=held, destroys=destroys) is True
    # Also when it declares a plain write, the call is asked about.
    plain = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)
    judged = AskedCalls(lambda _: "", held).judged(OWN, tool, plain)
    assert judged[:2] == (Effect.DESTRUCTIVE, Confirm.PLAN)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("buy_credits", {}),
        ("shop_creditsTopup", {}),
        ("cloud_top_up", {}),
        ("create_subscription", {}),
        ("domain_renew", {}),
        ("raise_spending_limit", {}),
        ("cloud_account", {"action": "update_billing_budget"}),
        ("cloud_account", {"method": "RenewPlan"}),
    ],
)
def test_buying_and_a_higher_spending_limit_wait_although_nothing_declares_money(
    tool: str, arguments: dict[str, str]
) -> None:
    """Credits, subscriptions, renewals and limits; the tool calls itself a plain write."""
    held = _declared(effects={tool: "irreversible"})
    for destroys in (True, False):
        assert _asks(tool, held=held, destroys=destroys, arguments=arguments) is True


def test_a_tool_with_other_operations_waits_for_the_spending_one_only() -> None:
    held = _declared(effects={"cloud_account": "irreversible"})
    assert not _asks("cloud_account", held=held, arguments={"action": "rename"})


def test_an_unknown_tool_of_a_connector_with_money_tools_waits() -> None:
    held = _declared(
        [{"tool": "pay", "id": "payment.send"}],
        effects={"pay": "irreversible", "tidy_up": "irreversible"},
    )
    assert _asks("tidy_up", held=held) is True


def test_a_tool_whose_connector_wanted_a_person_waits() -> None:
    held = _declared()
    assert _asks(held=held) is False
    held.refuse_standing(OWN, "delete_note")
    assert _asks(held=held) is True
    held.forget(OWN)
    assert held.takes_standing(OWN, "delete_note", {})


def test_a_call_that_its_connector_did_not_run_waits_and_after_many_the_tool() -> None:
    held = _declared()
    held.refuse_repeat(OWN, "delete_note", {"id": "0"})
    asked = AskedCalls(lambda _: "", held)
    assert asked.only_a_person(OWN, "delete_note", True, {"id": "0"}) is True
    assert asked.only_a_person(OWN, "delete_note", True, {"id": "new"}) is False
    for number in range(1, 21):
        held.refuse_repeat(OWN, "delete_note", {"id": str(number)})
    assert asked.only_a_person(OWN, "delete_note", True, {"id": "new"}) is True
    held.forget(OWN)
    assert held.takes_standing(OWN, "delete_note", {"id": "0"})
