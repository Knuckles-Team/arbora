"""Which connector calls the bypass never covers (ARBORA-OPS-R918.29)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.finance.released_money_tools import is_stop
from arbora.api.registry import Confirm, Effect, FreeInRun, PrincipalRule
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
    # A tool that changes rights is no payment, and it stays with the person as well
    # (ARBORA-OPS-R918.29.3).
    assert _asks("keycloak_create_user", destroys=destroys) is True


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


def test_a_pack_that_was_read_without_a_proof_covers_nothing(
    proof: dict[str, str],
) -> None:
    proof.clear()
    assert _asks(held=_declared(evidence="")) is True


PAYMENTS: list[dict[str, Any]] = [
    {"held": _declared(said={"delete_note": ("money",)})},
    {"held": _declared([{"tool": "delete_note", "id": "payment.send"}])},
    {"tool": "buy_credits"},
    {"tool": "run_action", "arguments": {"action": "buy_credits"}},
    {"tool": "emerald_submit_order"},
    {"tool": "erpnext_submit_salary_slips"},
]


def _judge(case: dict[str, Any]) -> tuple[AskedCalls, str, Any]:
    calls = AskedCalls(lambda _: "", case.get("held") or _declared())
    return calls, case.get("tool", "delete_note"), case.get("arguments")


@pytest.mark.spec("ARBORA-OPS-R918.72")
@pytest.mark.parametrize("case", PAYMENTS)
def test_a_call_that_pays_says_so_and_always_asks(case: dict[str, Any]) -> None:
    calls, tool, arguments = _judge(case)
    assert calls.pays(OWN, tool, arguments) is True
    plain = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)
    assert calls.judged(OWN, tool, plain, arguments)[1] is Confirm.PLAN


@pytest.mark.spec("ARBORA-OPS-R918.72")
@pytest.mark.parametrize("held", [_declared(), Declarations()])
def test_an_unknown_tool_with_a_plain_name_is_no_payment(held: Any) -> None:
    """Else a person without sign-in could no longer delete anything through a connector."""
    calls = AskedCalls(lambda _: "", held)
    assert calls.pays(OWN, "delete_note", {}) is False
    assert AskedCalls(lambda _: "", None).pays(OWN, "delete_note", None) is False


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
    held = _declared(
        effects={"delete_note": "irreversible"},
        said={} if said is None else {"delete_note": said},
    )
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
    # Calling itself a read does not help (R918.72).
    reads = (Effect.READ, Confirm.NONE, PrincipalRule.ANY)
    assert calls.judged(OWN, tool, reads) == judged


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
    given = [{}, {"action": action}][action is not None]
    asked = calls.judged(OWN, tool, PLAIN, given) != PLAIN
    assert asked is waits


GRAVE = (Effect.DESTRUCTIVE, Confirm.PLAN, PrincipalRule.ANY)
STOPS = [
    ("emerald_orders", {"action": "halt"}),
    ("emerald_orders", {"action": "cancel", "order_id": "7"}),
    ("emerald_orders_halt", {"reason": "buy signal was wrong"}),
    ("emerald_orders_cancel", {"order_id": "7", "symbol": None}),
    ("emerald_payments_halt", {}),
    ("emerald_xrpl_halt", {}),
]


@pytest.mark.parametrize("declared", [PLAIN, GRAVE], ids=["write", "destroys"])
@pytest.mark.parametrize("evidence", ["", "evidence:0"], ids=["none", "dropped"])
@pytest.mark.parametrize(("tool", "arguments"), STOPS)
def test_a_reviewed_stop_runs_at_once_also_without_a_proof(
    tool: str, arguments: Any, evidence: str, declared: Any, proof: dict[str, str]
) -> None:
    """A brake that waits for a person is none, whether the bypass is on or off."""
    proof.clear()
    held = _declared(effects={tool: "irreversible"}, evidence=evidence)
    calls = AskedCalls(lambda _: "", held)
    assert calls.judged(OWN, tool, declared, arguments) == PLAIN
    assert _asks(tool, held=held, destroys=True, arguments=arguments) is False
    assert calls.free_in_run(OWN, tool, arguments) is FreeInRun.ALWAYS
    more = {**arguments, "operation": "buy"}
    assert calls.judged(OWN, tool, declared, more) != PLAIN
    assert _asks(tool, held=held, destroys=True, arguments=more) is True
    assert calls.free_in_run(OWN, tool, more) is None


@pytest.mark.spec("ARBORA-OPS-R918.72")
@pytest.mark.parametrize(("tool", "arguments"), STOPS)
def test_a_reviewed_stop_is_no_payment(tool: str, arguments: Any) -> None:
    calls = AskedCalls(lambda _: "", _declared(said={tool: ("money",)}))
    assert calls.pays(OWN, tool, arguments) is False
    assert calls.pays(OWN, tool, {**arguments, "operation": "buy"}) is True


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        *(
            ("emerald_orders", {"action": "cancel", **more})
            for more in (
                {"then": "submit"},
                {"sub_action": "submit"},
                {"replace": {"side": "buy"}},
                {"data": '{"action":"submit"}'},
                {"side": "buy"},
                {"order_id": {"side": "buy"}},
                {"order_id": ["7", "8"]},
            )
        ),
        ("emerald_orders_halt", {"resume": True}),
        ("emerald_orders_halt", {"action": "halt"}),
        ("emerald_orders_halt", ["resume"]),
        ("emerald_orders", {"action": ["cancel"]}),
        ("emerald_orders", None),
    ],
    ids=str,
)
def test_a_stop_that_says_anything_else_is_an_ordinary_call(
    tool: str, arguments: Any
) -> None:
    calls = AskedCalls(lambda _: "", _declared(effects={tool: "irreversible"}))
    assert calls.free_in_run(OWN, tool, arguments) is None
    assert is_stop(tool, arguments) is False


@pytest.mark.parametrize(("tool", "arguments"), STOPS)
def test_a_stop_waits_where_the_operator_or_nobody_knows_the_server(
    tool: str, arguments: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _declared(effects={tool: "irreversible"})
    listed = AskedCalls(lambda _: "changes", held)
    assert listed.judged(OWN, tool, PLAIN, arguments) != PLAIN
    policy = SimpleNamespace(server_class=ServerClass.EXTERNAL)
    monkeypatch.setattr(asked_calls, "policy_for", lambda _server: policy)
    foreign = AskedCalls(lambda _: "", held)
    assert foreign.judged(OWN, tool, GRAVE, arguments) == GRAVE
    assert _asks(tool, held=held, destroys=False, arguments=arguments) is True
    assert [each.free_in_run(OWN, tool, arguments) for each in (listed, foreign)] == [
        None,
        None,
    ]


def test_the_cancel_of_an_offer_on_a_chain_is_no_reviewed_stop() -> None:
    """It signs and pays a transaction."""
    calls = AskedCalls(lambda _: "", _declared())
    assert calls.judged(OWN, "emerald_xrpl_offer_cancel", GRAVE, {}) == GRAVE
    assert calls.free_in_run(OWN, "emerald_xrpl_offer_cancel", {}) is None


FALSE_HITS = [
    "microsoft_update_subscription",
    "delete_queue_bulk",
    "radarr_put_delayprofile_reorder_id",
]


@pytest.mark.spec("ARBORA-FLEET-R103.8")
@pytest.mark.parametrize("tool", FALSE_HITS)
@pytest.mark.parametrize("missing", ["", "proof", "list", "no money"])
def test_a_false_hit_is_known_only_with_a_proven_pack_without_money(
    tool: str, missing: str
) -> None:
    held = _declared(
        effects={tool: "irreversible"},
        said={"list": {}, "no money": {tool: ("money",)}}.get(missing, {tool: ()}),
        evidence={"proof": "evidence:0"}.get(missing, PROOF),
    )
    waits = bool(missing)
    for destroys in (True, False):
        assert _asks(tool, held=held, destroys=destroys) is waits
    bought = {"action": "purchase"}
    assert _asks(tool, held=held, arguments=bought) is True
    other = {tool: ()}
    longer = _declared(effects={f"{tool}_and_pay": "irreversible"}, said=other)
    assert _asks(f"{tool}_and_pay", held=longer) is True


@pytest.mark.parametrize(
    ("tool", "arguments", "waits"),
    [
        ("batch", {}, True),
        ("batch_request", {}, True),
        ("notes_batch", {}, True),
        ("notes_graph_batch", {}, True),
        ("notes_composite", {}, True),
        ("notes_bulk_delete_pages", {"ids": [1, 2]}, False),
        ("notes_bulk_delete_users", {"requests": [{"id": 1}]}, True),
        ("notes_bulk_delete_users", {"body": {"operations": []}}, True),
        ("notes_bulk_delete_users", {"payload": '{"urls": ["x"]}'}, True),
        ("notes_bulk_run_command", {}, True),
        ("notes_bulk_update_items", {"items": [{"method": "POST"}]}, True),
        ("notes_bulk_update_items", {"items": [{"path": "/v1/billing"}]}, True),
        ("notes_bulk_update_items", {"data": {"a": [{"b": {"op": "x"}}]}}, True),
        ("notes_bulk_update_items", {"url": "https://example.org"}, True),
        ("notes_bulk_update_items", {"mutations": []}, True),
        ("notes_bulk_update_items", {"items": [{"id": 1, "name": "a"}]}, False),
    ],
)
def test_a_batch_is_general_only_when_it_holds_other_calls(
    tool: str, arguments: Any, waits: bool
) -> None:
    held = _declared(effects={tool: "irreversible"})
    assert _asks(tool, held=held, arguments=arguments) is waits


@pytest.mark.parametrize(
    ("effect", "reading", "evidence", "refused"),
    [
        (Effect.DESTRUCTIVE, True, "evidence:0", True),
        (Effect.ADMIN, True, "", True),
        (Effect.DESTRUCTIVE, True, PROOF, False),
        (Effect.DESTRUCTIVE, False, "evidence:0", False),
        (Effect.WRITE, True, "evidence:0", False),
    ],
)
def test_nobody_is_asked_while_the_connector_is_being_read(
    effect: Effect, reading: bool, evidence: str, refused: bool
) -> None:
    """A person is asked only when the reading has ended without a proof (R103.8)."""
    from arbora.api.invoke.pipeline import OperationRefused

    held = _declared(evidence=evidence)
    held.being_read = {OWN: reading}.__getitem__
    calls = AskedCalls(lambda _: "", held)
    if not refused:
        calls.require_pack(OWN, effect)
        return
    with pytest.raises(OperationRefused) as refusal:
        calls.require_pack(OWN, effect)
    assert refusal.value.code == "UNAVAILABLE"
    assert refusal.value.details["reason"] == "connector_is_being_read"


@pytest.mark.spec("ARBORA-FLEET-R101.55")
def test_nobody_is_asked_between_the_import_of_a_pack_and_its_settling(
    tmp_path: Any,
) -> None:
    """The pack is held and proven, and its own effects do not count yet."""
    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.fleet.settled_effects import hold_effects, settle_effects
    from tests.fleet.test_release_proof import ONE, _view

    view = _view(tmp_path, **{OWN: ONE})
    view.replace(())
    release_proof.keep_proof(OWN, PROOF)
    held = _declared(evidence=PROOF)
    held.being_read = lambda _server: True
    calls = AskedCalls(lambda _: "", held)
    hold_effects(OWN)
    with pytest.raises(OperationRefused) as refusal:
        calls.require_pack(OWN, Effect.DESTRUCTIVE)
    assert refusal.value.details["reason"] == "connector_is_being_read"
    settle_effects(OWN, PROOF, "digest")
    calls.require_pack(OWN, Effect.DESTRUCTIVE)


def test_a_connector_is_being_read_until_the_pass_is_through_with_it() -> None:
    from arbora.fleet.onboarding_service import ConnectorsInHand

    hand = ConnectorsInHand()
    assert hand.works_on(OWN), "before the first pass"
    hand.take([OWN, "other"])
    assert hand.works_on(OWN)
    hand.give_back([OWN])
    assert (hand.works_on(OWN), hand.works_on("other")) == (False, True)
    hand.take(())  # a pass that failed
    assert not hand.works_on("other")


def test_a_reading_that_hangs_asks_a_person_after_ten_minutes() -> None:
    from arbora.fleet.onboarding_service import ConnectorsInHand

    now = [0.0]
    hand = ConnectorsInHand(clock=lambda: now[0])
    now[0] = 599.0
    assert hand.works_on(OWN), "the start still reads"
    now[0] = 600.0
    assert not hand.works_on(OWN), "the start hangs"
    hand.take([OWN])
    assert hand.works_on(OWN)
    now[0] = 1200.0
    assert not hand.works_on(OWN), "the import hangs"


@pytest.mark.parametrize("missing", ["pack", "proof", "own"])
def test_a_look_is_milder_only_with_a_proven_declaration(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = "emerald_orders"
    held = {
        "pack": _declared(effects={tool: "irreversible"}, admitted=False),
        "proof": _declared(effects={tool: "irreversible"}, evidence="evidence:0"),
        "own": _declared(effects={tool: "irreversible"}),
    }[missing]
    if missing == "own":
        policy = SimpleNamespace(server_class=ServerClass.PENDING)
        monkeypatch.setattr(asked_calls, "policy_for", lambda _server: policy)
    calls = AskedCalls(lambda _: "", held)
    assert calls.judged(OWN, tool, PLAIN, {"action": "status"}) != PLAIN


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
