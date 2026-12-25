"""Which connector calls the bypass never covers (ARBORA-OPS-R918.29)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet import asked_calls, release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations
from arbora.fleet.server_class import ServerClass

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

OWN = "notes"
PROOF = "evidence:1"


@pytest.fixture(autouse=True)
def proof(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The release that arbora holds a proof of, by server."""
    held = {OWN: PROOF}
    monkeypatch.setattr(release_proof, "proven_evidence", lambda s: held.get(s, ""))
    return held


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
    capabilities: Any = (),
    *,
    admitted: bool = True,
    effects: Any = None,
    said: Any = None,
    evidence: str = PROOF,
) -> Declarations:
    held = Declarations()
    effects = effects or dict.fromkeys(TOOLS, "irreversible")
    held.take_over(
        OWN,
        deployed=object(),
        declaration={"connector": OWN, "capabilities": list(capabilities)},
        effects=effects,
        consequences=dict.fromkeys(effects, ()) if said is None else said,
        evidence=evidence,
    )
    held._deployed = {True: held._deployed, False: {}}[admitted]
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


@pytest.mark.spec("ARBORA-FLEET-R103.8")
@pytest.mark.parametrize("now", ["", "evidence:2"])
def test_a_pack_from_before_the_proof_of_now_covers_nothing(
    now: str, proof: dict[str, str]
) -> None:
    """The proof was dropped, or a new release is proven and its pack not yet read."""
    held = _declared()
    assert _asks(held=held) is False
    proof[OWN] = now
    for destroys in (True, False):
        assert _asks(held=held, destroys=destroys) is True
    assert _asks("emerald_orders_halt", held=held, destroys=False) is True


def test_a_pack_that_was_read_without_a_proof_covers_nothing(
    proof: dict[str, str],
) -> None:
    proof.clear()
    assert _asks(held=_declared(evidence="")) is True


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
    ("destroys", "said", "waits"),
    [
        (True, (), False),
        (True, ("delete", "outsiders"), False),
        (True, ("money",), True),
        (True, None, True),
        (False, (), False),
        (False, None, False),
        (False, ("money",), True),
    ],
)
@pytest.mark.spec("ARBORA-FLEET-R103.8")
def test_a_tool_that_destroys_is_covered_when_its_accepted_pack_rules_money_out(
    destroys: bool, said: tuple[str, ...] | None, waits: bool
) -> None:
    held = _declared(said={} if said is None else {"delete_note": said})
    assert _asks(held=held, destroys=destroys) is waits
    held.forget(OWN)
    assert held.consequences_of(OWN, "delete_note") is None


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("buy_credits", {}), ("delete_note", {"action": "buy_credits"})],
)
@pytest.mark.spec("ARBORA-FLEET-R103.8")
def test_an_empty_list_does_not_hide_a_name_about_spending(
    tool: str, arguments: Any
) -> None:
    held = _declared(effects={tool: "irreversible"})
    for destroys in (True, False):
        assert _asks(tool, held=held, destroys=destroys, arguments=arguments) is True


@pytest.mark.parametrize("tool", ["graphql", "run_command", "browser_click", "batch"])
@pytest.mark.spec("ARBORA-FLEET-R103.8")
def test_a_tool_that_does_what_its_arguments_say_always_waits(tool: str) -> None:
    """Also when its pack says that it costs nothing."""
    held = _declared(effects={tool: "irreversible"})
    for destroys in (True, False):
        assert _asks(tool, held=held, destroys=destroys) is True


@pytest.mark.parametrize("tool", ["buy_credits", "raise_spending_limit"])
def test_a_plain_write_named_after_spending_asks_with_and_without_the_bypass(
    tool: str,
) -> None:
    held = _declared(effects={tool: "irreversible"})
    assert _asks(tool, held=held, destroys=False) is True
    calls = AskedCalls(lambda _: "", held)
    judged = calls.judged(OWN, tool, (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY))
    assert judged[:2] == (Effect.DESTRUCTIVE, Confirm.PLAN)
    reads = (Effect.READ, Confirm.NONE, PrincipalRule.ANY)
    assert calls.judged(OWN, tool, reads) == reads


@pytest.mark.parametrize(("action", "waits"), [("rename", False), ("buyCredits", True)])
def test_a_tool_with_other_operations_waits_for_the_spending_one_only(
    action: str, waits: bool
) -> None:
    held = _declared(effects={"cloud_account": "irreversible"})
    given = {"params": {"Action": action}}
    found = _asks("cloud_account", held=held, destroys=False, arguments=given)
    assert found is waits


PLAIN = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)


@pytest.mark.parametrize(
    ("tool", "action", "waits"),
    [
        ("emerald_orders", "halt", False),
        ("emerald_orders", "cancel", False),
        ("emerald_orders", "status", False),
        ("emerald_orders_halt", None, False),
        ("emerald_payments_halt", None, False),
        # A name that only begins or ends like a stop is none.
        ("emerald_orders", "cancel_and_rebuy", True),
        ("emerald_orders", "status_upgrade", True),
        ("emerald_orders", "halt;submit", True),
        ("emerald_orders", ["halt"], True),
        ("emerald_orders", "Cancel ", True),
        ("emerald_orders", ["cancel"], True),
        ("emerald_orders_cancel_and_rebuy", None, True),
        ("emerald_orders_status_upgrade", None, True),
        ("emerald_orders_halt", "rebuy", True),
        ("rebuy_emerald_orders", "halt", True),
        ("cancel_and_rebuy", None, True),
    ],
)
def test_a_stop_and_a_look_of_an_order_tool_wait_for_nobody(
    tool: str, action: Any, waits: bool
) -> None:
    calls = AskedCalls(lambda _: "", _declared(effects={tool: "irreversible"}))
    asked = calls.judged(OWN, tool, PLAIN, {"action": action}) != PLAIN
    assert asked is waits


@pytest.mark.parametrize("tool", ["emerald_orders", "emerald_orders_halt"])
@pytest.mark.parametrize("missing", ["pack", "proof", "own"])
def test_a_stop_is_milder_only_with_a_proven_declaration(
    tool: str, missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = {
        "pack": _declared(effects={tool: "irreversible"}, admitted=False),
        "proof": _declared(effects={tool: "irreversible"}, evidence="evidence:0"),
        "own": _declared(effects={tool: "irreversible"}),
    }[missing]
    if missing == "own":
        policy = SimpleNamespace(server_class=ServerClass.PENDING)
        monkeypatch.setattr(asked_calls, "policy_for", lambda _server: policy)
    judged = AskedCalls(lambda _: "", held).judged(OWN, tool, PLAIN, {"action": "halt"})
    assert judged != PLAIN


@pytest.mark.parametrize(
    "more",
    [
        {"operation": "buy"},
        {"operation": "cancel"},
        {"params": {"tool": "x"}},
        {"params_json": '{"action": "submit"}'},
    ],
)
def test_a_cancel_with_another_choice_beside_it_waits(more: dict[str, Any]) -> None:
    held = _declared(effects={"emerald_orders": "irreversible"})
    calls = AskedCalls(lambda _: "", held)
    given = {"action": "cancel", "order_id": "7"}
    assert calls.judged(OWN, "emerald_orders", PLAIN, given) == PLAIN
    judged = calls.judged(OWN, "emerald_orders", PLAIN, {**given, **more})
    assert judged != PLAIN


@pytest.mark.parametrize(
    ("capability", "waits"),
    [
        ("venue.orders.cancel", False),
        ("venue.orders.submit", True),
        ("venue.portfolio", True),
    ],
)
def test_a_tool_that_its_pack_declares_as_the_cancel_of_an_order_runs(
    capability: str, waits: bool
) -> None:
    tool = "withdraw_order"
    held = _declared([{"tool": tool, "id": capability}], effects={tool: "irreversible"})
    calls = AskedCalls(lambda _: "", held)
    assert (calls.judged(OWN, tool, PLAIN, {"id": "7"}) != PLAIN) is waits
    bought = {"id": "7", "action": "buy"}
    assert calls.judged(OWN, tool, PLAIN, bought) != PLAIN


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
    assert held.takes_standing(OWN, "delete_note")
