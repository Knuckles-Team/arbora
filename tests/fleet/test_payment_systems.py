"""What pays although its tool says less, and which servers move money (R918.72)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.core.tool_words import named_as_spending, reads_and_spends
from arbora.fleet import asked_calls, release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations
from arbora.fleet.listed_servers import is_payment_server
from arbora.fleet.server_class import ServerClass

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.72")

SHOP, PROOF = "shop", "evidence:1"
READ = (Effect.READ, Confirm.NONE, PrincipalRule.ANY)
PLAIN = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)
ASKS = (Effect.DESTRUCTIVE, Confirm.PLAN, PrincipalRule.ANY)


@pytest.fixture(autouse=True)
def proven(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    held = {SHOP: PROOF}
    monkeypatch.setattr(release_proof, "proven_evidence", lambda s: held.get(s, ""))
    policy = SimpleNamespace(server_class=ServerClass.CONNECTOR)
    monkeypatch.setattr(asked_calls, "policy_for", lambda _server: policy)
    return held


def _calls(
    *tools: str,
    said: dict[str, tuple[str, ...]] | None = None,
    capabilities: tuple[tuple[str, str], ...] = (),
    marked: bool = False,
) -> AskedCalls:
    held = Declarations()
    held.take_over(
        SHOP,
        deployed=object(),
        declaration={
            "connector": SHOP,
            "capabilities": [{"tool": t, "id": c} for t, c in capabilities],
        },
        effects=dict.fromkeys(tools, "irreversible"),
        consequences=said or {},
        evidence=PROOF,
    )
    return AskedCalls(lambda _: "", held, lambda _: marked)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("stripe_create_payment", {}),
        ("stripe_refund_payment", {}),
        ("buy_credits", {}),
        ("get_or_create_checkout_session", {}),
        ("confirm_intent", {}),
        ("cloud_account", {"action": "buyCredits"}),
        ("cloud_account", {"action": "order"}),
        ("find_offers", {"params": {"action": "accept_offer"}}),
        ("stripe_api_request", {"method": "POST", "path": "/v1/payouts"}),
        ("shop_graphql", {"query": "mutation { orderCreate { id } }"}),
    ],
)
def test_a_payment_that_calls_itself_a_read_asks(tool: str, arguments: Any) -> None:
    calls = _calls(tool)
    assert calls.pays(SHOP, tool, arguments, Effect.READ) is True
    assert calls.judged(SHOP, tool, READ, arguments) == ASKS


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_payments", {}),
        ("stripe_get_payment", {}),
        ("get_transfer_status", {}),
        ("order_book", {"depth": 5}),
        ("upgrade_to_enterprise_status", {}),
        ("transfer_upload_limit", {}),
        ("list_open_positions", {}),
        ("search", {"type": "order", "query": "refund"}),
        ("search", {"a": {"b": {"c": {"d": {"e": {"f": {"g": 1}}}}}}}),
        ("fetch_url_metadata", {"url": "https://example.org/orders"}),
        ("stripe_api_request", {"method": "GET", "path": "/v1/payouts"}),
    ],
)
def test_a_look_at_payments_waits_for_nobody(tool: str, arguments: Any) -> None:
    for calls in (_calls(tool), _calls(tool, marked=True)):
        assert calls.pays(SHOP, tool, arguments, Effect.READ) is False
        assert calls.judged(SHOP, tool, READ, arguments) == READ


@pytest.mark.parametrize(
    "calls",
    [
        _calls("look", said={"look": ("money",)}),
        _calls("look", capabilities=(("look", "payment.send"),)),
    ],
    ids=["pack", "capability"],
)
def test_a_read_that_its_connector_calls_money_asks(calls: AskedCalls) -> None:
    assert calls.judged(SHOP, "look", READ, {}) == ASKS
    assert calls.pays(SHOP, "look", {}, Effect.READ) is True


@pytest.mark.parametrize(
    ("tool", "arguments", "pays"),
    [
        ("api_request", {"method": "POST", "path": "/v1/notes"}, False),
        ("api_request", {"method": "POST", "path": "/v1/payouts"}, True),
        ("shop_graphql", {"query": "mutation { orderCreate { id } }"}, True),
        ("execute_sql", {"sql": "delete from notes"}, False),
        ("send_json", {"path": "/transfer", "json": {"to": "x"}}, True),
        ("post", {"url": "https://a.example/notes", "body": "{}"}, False),
        ("notes_batch", {}, False),
    ],
)
def test_a_call_that_passes_anything_on_always_asks(
    tool: str, arguments: Any, pays: bool
) -> None:
    calls = _calls(tool)
    assert calls.judged(SHOP, tool, PLAIN, arguments) == ASKS
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is pays
    marked = _calls(tool, marked=True)
    assert marked.pays(SHOP, tool, arguments, Effect.WRITE) is True


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("send_message", {"text": "hello", "channel": "a"}),
        ("send_file", {"path": "/srv/a.txt", "caption": "a"}),
        ("add_bookmark", {"url": "https://example.org", "query": "a"}),
        ("create_process_instance", {}),
        ("store_currency_exchange_rate", {}),
    ],
)
def test_an_ordinary_write_still_runs_without_a_question(
    tool: str, arguments: Any
) -> None:
    calls = _calls(tool)
    assert calls.judged(SHOP, tool, PLAIN, arguments) == PLAIN
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is False


SPENDING = (
    "confirm_intent capture_intent disburse remit settle convert_funds "
    "exchange_currency send_tip close_position open_long lend borrow boost_post "
    "create_droplet resize_instance"
).split()


@pytest.mark.parametrize("tool", SPENDING)
def test_a_harmless_word_for_spending_is_known(tool: str) -> None:
    assert named_as_spending(tool, {}) is True
    assert reads_and_spends(f"list_{tool}s", {}) is False
    assert _calls(tool).judged(SHOP, tool, PLAIN, {}) == ASKS


#: What makes the server a payment system, though the called tool says nothing of money.
SYSTEMS: dict[str, dict[str, Any]] = {
    "capability": {"capabilities": (("send", "payment.send"),)},
    "table": {"tools": ("emerald_payments_send",)},
    "operator": {"marked": True},
}


def _system(kind: str, **more: Any) -> AskedCalls:
    facts = {**SYSTEMS[kind], **more}
    return _calls("update_customer", *facts.pop("tools", ()), **facts)


@pytest.mark.parametrize("kind", SYSTEMS)
def test_every_change_at_a_payment_system_pays(
    kind: str, proven: dict[str, str]
) -> None:
    calls = _system(kind)
    for tool in ("update_customer", "not_in_the_pack"):
        assert calls.pays(SHOP, tool, {}, Effect.WRITE) is True
        assert calls.judged(SHOP, tool, PLAIN, {}) == ASKS
        assert calls.only_a_person(SHOP, tool, True, {}) is True
    # Without the proof the pack still counts against the tool, never for it.
    proven.clear()
    assert calls.pays(SHOP, "update_customer", {}, Effect.WRITE) is True


@pytest.mark.parametrize("kind", ["table", "operator"])
def test_only_the_proven_pack_says_that_a_tool_there_costs_nothing(
    kind: str, proven: dict[str, str]
) -> None:
    calls = _system(kind, said={"update_customer": ()})
    assert calls.pays(SHOP, "update_customer", {}, Effect.WRITE) is False
    assert calls.judged(SHOP, "update_customer", PLAIN, {}) == PLAIN
    assert calls.pays(SHOP, "send", {}, Effect.WRITE) is True
    proven[SHOP] = "evidence:2"
    assert calls.pays(SHOP, "update_customer", {}, Effect.WRITE) is True


@pytest.mark.parametrize(
    "calls",
    [
        _calls(
            "update_customer",
            capabilities=(("update_customer", "workload.scale.deployment"),),
        ),
        _calls("update_customer", "send", said={"send": ("money",)}),
        _calls("update_customer", "erpnext_create_payroll_entry"),
        _calls("update_customer", "postiz_reset_credits"),
    ],
    ids=["none", "pack", "payroll", "credits"],
)
def test_one_tool_for_money_makes_no_payment_system(calls: AskedCalls) -> None:
    """The word of a pack or of the table about one tool holds for that tool."""
    assert calls.is_payment_system(SHOP) is False
    assert calls.pays(SHOP, "update_customer", {}, Effect.WRITE) is False
    assert calls.judged(SHOP, "update_customer", PLAIN, {}) == PLAIN


UNMARKED = ("list_api_keys", "erpnext_get_document", "list_payments", "get_order")


@pytest.mark.parametrize("tool", UNMARKED)
def test_a_look_that_is_only_not_marked_as_a_read_is_no_payment(tool: str) -> None:
    """It asks as before, because its connector marks it as one that destroys."""
    for calls in (_calls(tool), _calls(tool, marked=True)):
        assert calls.pays(SHOP, tool, {}) is False
        assert calls.judged(SHOP, tool, ASKS, {}) == ASKS
    for more in ("find_and_order", "get_or_buy", "status_upgrade", "charge_total"):
        assert _calls(more, marked=True).pays(SHOP, more, {}) is True


SQL = "insert into `tabPayment Entry` values (1)"


@pytest.mark.parametrize(
    ("tool", "arguments", "pays"),
    [
        ("erpnext_create_document", {"doctype": "Payment Entry"}, True),
        ("erpnext_create_document", {"doctype": "Journal Entry"}, True),
        ("erpnext_submit_document", {"doctype": "Salary Slip", "name": "1"}, True),
        ("erpnext_create_document", {"doctype": "Customer"}, False),
        (
            "erpnext_update_document",
            {"doctype": "Customer", "name": "Ann", "data": {"city": "Rome"}},
            False,
        ),
        (
            "erpnext_create_document",
            {"doctype": "Customer", "data": '{"doctype": "Payment Entry"}'},
            True,
        ),
        ("api_request", {"method": "POST", "path": "/billing/purchase"}, True),
        ("api_request", {"method": "POST", "path": "/api/Journal%20Entry"}, True),
        ("api_request", {"method": "POST", "path": "/api/notes"}, False),
        ("graphql", {"query": "mutation { creditsPurchase { id } }"}, True),
        ("graphql", {"query": "mutation { noteCreate { id } }"}, False),
        ("execute_sql", {"sql": SQL}, True),
        ("execute_sql", {"sql": "update notes set a = 1"}, False),
        # Nothing says what these do.
        ("api_request", {"method": "POST"}, True),
        ("execute_sql", {}, True),
        ("api_request", {"path": "/x", "a": {"b": {"c": {"d": {"e": [[1]]}}}}}, True),
    ],
)
@pytest.mark.parametrize("money", ["erpnext_create_payroll_entry", "send"])
def test_a_tool_for_anything_beside_one_for_money_is_judged_by_its_arguments(
    tool: str, arguments: Any, pays: bool, money: str
) -> None:
    calls = _calls(tool, money, said={"send": ("money",)})
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is pays


@pytest.mark.parametrize(
    "money",
    ["postiz_reset_credits", "craft_suite_stripe_create_checkout_session_json_handler"],
)
def test_a_raw_request_to_a_purchase_address_pays(money: str) -> None:
    calls = _calls("api_request", money)
    bought = {"method": "POST", "url": "https://a.example/credits/buy"}
    assert calls.pays(SHOP, "api_request", bought, Effect.WRITE) is True
    posted = {"method": "POST", "url": "https://a.example/posts"}
    assert calls.pays(SHOP, "api_request", posted, Effect.WRITE) is False
    assert calls.judged(SHOP, "api_request", PLAIN, posted) == ASKS


@pytest.mark.parametrize(
    ("config", "named"),
    [
        (SimpleNamespace(fleet_payment_servers=["shop"]), True),
        (SimpleNamespace(fleet_payment_servers=[]), False),
        (SimpleNamespace(fleet_payment_servers=None), True),
        (SimpleNamespace(), True),
    ],
)
def test_the_operator_names_a_payment_server(config: Any, named: bool) -> None:
    assert is_payment_server("shop", config) is named


def test_the_setting_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.core.settings import RuntimeConfig

    monkeypatch.setenv("FLEET_PAYMENT_SERVERS", json.dumps(["shop"]))
    assert RuntimeConfig().fleet_payment_servers == ["shop"]
