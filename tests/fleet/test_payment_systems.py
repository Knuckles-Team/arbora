"""What pays although its tool says less, and which servers move money (R918.72)."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.finance import released_money_tools
from arbora.api.errors import FleetRefusal
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.api.registry.spec import FreeInRun
from arbora.core.call_texts import beside_the_loop
from arbora.core.payment_facts import holds_payment_facts
from arbora.core.tool_words import named_as_spending, reads_and_spends
from arbora.fleet import asked_calls, release_proof, server_registry
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations
from arbora.fleet.gateway_ops import AdmittedTool, ConfirmingTools, FleetGateway
from arbora.fleet.listed_servers import (
    is_payment_server,
    unregistered_payment_servers,
    warn_of_unregistered,
)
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
    connector: str = SHOP,
) -> AskedCalls:
    held = Declarations()
    held.take_over(
        SHOP,
        deployed=object(),
        declaration={
            "connector": connector,
            "capabilities": [{"tool": t, "id": c} for t, c in capabilities],
        },
        effects=dict.fromkeys(tools, "irreversible"),
        consequences=said or {},
        stated=dict.fromkeys(tools, "write"),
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
    "tool", ["emerald_xrpl_offer_cancel", "emerald_xrpl_wallet_create"]
)
def test_what_signs_on_a_ledger_pays_whatever_its_pack_says(tool: str) -> None:
    """A wrong statement of the connector takes no signature out of the question."""
    calls = _calls(tool, said={tool: ()}, connector="emerald-exchange-mcp")
    assert calls.pays(SHOP, tool, {}, Effect.WRITE) is True
    assert calls.judged(SHOP, tool, PLAIN, {}) == ASKS


@pytest.mark.parametrize(
    ("tool", "arguments", "pays"),
    [
        ("api_request", {"method": "POST", "path": "/v1/notes"}, False),
        ("api_request", {"method": "POST", "path": "/v1/payouts"}, True),
        ("api_request", {"method": "POST", "path": "/v1/pay%256futs"}, True),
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
    calls = _calls(tool, said={tool: ()})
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
    assert calls.is_payment_system(SHOP) is True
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


NOTHING: dict[str, tuple[str, ...]] = {"update_customer": ()}


@pytest.mark.parametrize(
    "calls",
    [
        _calls(
            "update_customer",
            said=NOTHING,
            capabilities=(("update_customer", "workload.scale.deployment"),),
        ),
        _calls("update_customer", "send", said={**NOTHING, "send": ("money",)}),
        _calls("update_customer", "erpnext_create_payroll_entry", said=NOTHING),
        _calls("update_customer", "postiz_reset_credits", said=NOTHING),
    ],
    ids=["none", "pack", "payroll", "credits"],
)
def test_one_tool_for_money_makes_no_payment_system(calls: AskedCalls) -> None:
    """The word of a pack or of the table about one tool holds for that tool."""
    assert calls.is_payment_system(SHOP) is False
    assert calls.pays(SHOP, "update_customer", {}, Effect.WRITE) is False
    assert calls.judged(SHOP, "update_customer", PLAIN, {}) == PLAIN


@pytest.mark.parametrize(
    "tool",
    [
        "get_payout",
        "get_new_subscription",
        "get_more_credits",
        "get_wallet_withdrawal",
        "fetch_transfer",
    ],
)
def test_a_name_that_looks_excuses_no_declared_change(tool: str) -> None:
    for calls in (_calls(tool), _calls(tool, marked=True)):
        assert calls.pays(SHOP, tool, {}, Effect.WRITE) is True
        assert calls.judged(SHOP, tool, PLAIN, {}) == ASKS
        assert calls.only_a_person(SHOP, tool, False, {}) is True
        assert calls.pays(SHOP, tool, {}) is False
        assert calls.judged(SHOP, tool, READ, {}) == READ


UNMARKED = ("list_api_keys", "erpnext_get_document", "list_payments", "get_order")


@pytest.mark.parametrize("tool", UNMARKED)
def test_a_look_that_is_only_not_marked_as_a_read_is_no_payment(tool: str) -> None:
    """It asks as before, because its connector marks it as one that destroys."""
    for calls in (_calls(tool), _calls(tool, marked=True)):
        assert calls.pays(SHOP, tool, {}) is False
        assert calls.judged(SHOP, tool, ASKS, {}) == ASKS
    for more in ("find_and_order", "get_or_buy", "status_upgrade", "charge_total"):
        assert _calls(more, marked=True).pays(SHOP, more, {}) is True


#: What the pack says beside a tool that the reviewed table does not know.
TOLD: dict[str, dict[str, tuple[str, ...]]] = {"send": {"send": ("money",)}}
SQL = "insert into `tabPayment Entry` values (1)"


@pytest.mark.parametrize(
    ("tool", "arguments", "pays"),
    [
        ("erpnext_create_document", {"doctype": "Payment Entry"}, True),
        ("erpnext_create_document", {"doctype": "Journal Entry"}, True),
        ("erpnext_submit_document", {"doctype": "Salary Slip", "name": "1"}, True),
        ("erpnext_create_document", {"doctype": "Bank Account"}, True),
        ("erpnext_create_document", {"doctype": "Loan"}, True),
        ("erpnext_create_document", {"doctype": "Additional Salary"}, True),
        ("erpnext_create_document", {"doctype": "Employee Advance"}, True),
        ("erpnext_create_document", {"doctype": "Bank Guarantee"}, True),
        ("erpnext_create_document", {"doctype": "Server Script"}, True),
        ("erpnext_create_document", {"doctype": "customer"}, True),
        ("erpnext_create_document", {"doctype": "\u0421ustomer"}, True),
        ("erpnext_create_document", {"data": {"city": "Rome"}}, True),
        ("erpnext_make_mapped_document", {"method": "a.b", "source_name": "1"}, True),
        ("erpnext_set_value", {"doctype": "Loan", "fieldname": "note"}, True),
        ("erpnext_create_document", {"doctype": "Customer"}, False),
        ("erpnext_create_document", {"doctype": "ToDo"}, False),
        (
            "erpnext_create_document",
            {"doctype": "Customer", "data": {"iban": "GB82WEST12345698765432"}},
            False,
        ),
        *(
            (
                "erpnext_create_document",
                {"doctype": "Customer", "data": {key: "Payment Entry"}},
                True,
            )
            for key in ("document_type", "voucher_type", "dt", "docType")
        ),
        (
            "erpnext_create_document",
            {"doctype": "Customer", "docs": json.dumps(json.dumps([{"dt": "Loan"}]))},
            True,
        ),
        (
            "erpnext_create_document",
            {"doctype": "Customer", "a": {"b": {"c": {"d": {"e": [[1]]}}}}},
            True,
        ),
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
        ("api_request", {"request": "POST /v1/payouts"}, True),
        ("api_request", {"verb": "POST", "href": "/v1/payouts"}, True),
        ("api_request", {"method": "POST", "path": "/v1/pay%256futs"}, True),
        ("api_request", {"method": "POST", "path": "/x", "body": '{"a":'}, True),
        ("api_request", {"method": "POST", "path": "/x", "dt": "N\u043ete"}, True),
        ("api_request", {"method": "POST", "path": "/api/J%6furnal%20Entry"}, True),
        ("execute_sql", {"q": "insert into payments values (1)"}, True),
        ("graphql", {"query": "{ notes { id } }"}, False),
        ("api_request", {"path": "/x", "note": "[[[[[[1]]]]]]"}, True),
        (
            "erpnext_create_document",
            {"doctype": "Customer", "note": "[[[[[[1]]]]]]"},
            True,
        ),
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
    calls = _calls(tool, money, said=TOLD.get(money))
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


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("run_shell", {"command": "ls"}),
        ("execute_code", {"code": "1 + 1"}),
        ("browser_click", {"selector": "#a"}),
        ("execute_sql", {"query": "delete from notes"}),
        ("execute_sql", {"query": "select 1; drop table notes"}),
        ("execute_sql", {"query": "with a as (delete from n returning *) select 1"}),
        ("execute_sql", {"text": "delete from notes"}),
        ("execute_sql", {"a": "delete from notes"}),
        ("list_sql_tables", {"sql": "drop table notes"}),
        ("api_request", {"request": "POST /v1/notes"}),
        (
            "batch_call",
            {"requests": [{"method": "GET", "path": "/a"}, {"method": "POST"}]},
        ),
        ("batch", {"calls": json.dumps([{"tool": "list_x"}, {"tool": "buy"}])}),
        ("batch_search", {"calls": [{"op": "find"}, {"op": "payout"}]}),
        ("wallet_tool", {"action": "payout"}),
        ("get_and_pay", {}),
        ("list_then_order", {}),
    ],
)
def test_a_tool_for_anything_is_no_read_because_it_says_so(
    tool: str, arguments: Any
) -> None:
    assert _calls(tool).judged(SHOP, tool, READ, arguments) == ASKS


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("execute_sql", {"query": "select total from payments"}),
        ("execute_sql", {"query": "with a as (select 1) select * from a;"}),
        ("execute_sql", {}),
        ("spark_list_sql_executions", {"details": "all"}),
        ("remote_check_ssh", {"host": "a"}),
        ("list_shell_sessions", {}),
        ("shop_graphql", {"query": "{ payments { id } }"}),
        ("get_orders_and_payments", {}),
        ("find_things", {"type": "invoice"}),
        ("wallet_tool", {"type": "payout"}),
        ("batch_call", {"requests": [{"method": "GET", "path": "/v1/payouts"}]}),
    ],
)
def test_a_tool_for_anything_that_only_reads_is_believed(
    tool: str, arguments: Any
) -> None:
    calls = _calls(tool)
    assert calls.judged(SHOP, tool, READ, arguments) == READ
    assert calls.pays(SHOP, tool, arguments, Effect.READ) is False


def test_a_general_tool_of_a_payment_system_has_to_say_what_it_does() -> None:
    """Also when the pack says that the tool costs nothing."""
    calls = _calls("api_request", said={"api_request": ()}, marked=True)
    note, hidden = {"method": "POST", "path": "/notes"}, {"method": "POST"}
    assert calls.pays(SHOP, "api_request", note, Effect.WRITE) is False
    assert calls.pays(SHOP, "api_request", hidden, Effect.WRITE) is True


ENTRY = {
    "data": {
        "transactions": [{"type": "transfer", "amount": "5", "currency_code": "EUR"}]
    }
}
BOOKS = [
    ("firefly-iii-mcp", "firefly_iii_store_transaction", ENTRY),
    (
        "firefly-iii-mcp",
        "firefly_iii_store_bill",
        {"data": {"amount_max": "5", "currency_code": "EUR"}},
    ),
    (
        "firefly-iii-mcp",
        "firefly_iii_update_budget_limit",
        {"data": {"amount": 5, "currency_code": "EUR"}},
    ),
    (
        "firefly-iii-mcp",
        "firefly_iii_store_account",
        {"data": {"iban": "GB82WEST12345698765432"}},
    ),
    (
        "twenty-mcp",
        "twenty_update_opportunity",
        {"amount": {"amountMicros": 5000000, "currencyCode": "EUR"}},
    ),
    (
        "erpnext-mcp",
        "erpnext_create_opportunity_from_lead",
        {"opportunity_amount": 5, "currency": "EUR"},
    ),
]


@pytest.mark.parametrize(("connector", "tool", "arguments"), BOOKS)
def test_to_write_a_figure_down_is_no_payment(
    connector: str, tool: str, arguments: Any, proven: dict[str, str]
) -> None:
    calls = _calls(tool, connector=connector)
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is False
    stated = _calls(tool, connector=connector, said={tool: ()})
    assert stated.judged(SHOP, tool, PLAIN, arguments) == PLAIN
    assert calls.judged(SHOP, tool, ASKS, arguments) == ASKS
    # Who says that it is money wins, and only the proven own connector is excused.
    proven[SHOP] = "evidence:2"
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is True


@pytest.mark.parametrize(
    "others",
    [
        {"marked": True},
        {"said": "money"},
        # The same name at another connector, and a tool that the pack does not name.
        {"connector": "shop-mcp"},
        {"connector": ""},
        {"named": "another_tool"},
    ],
)
@pytest.mark.parametrize(("connector", "tool", "arguments"), BOOKS)
def test_it_pays_when_somebody_says_so_or_it_is_another_tool(
    connector: str, tool: str, arguments: Any, others: dict[str, Any]
) -> None:
    facts: dict[str, Any] = {"connector": connector, "named": tool, **others}
    consequences = {tool: ("money",)[: len(facts.pop("said", ""))]}
    calls = _calls(facts.pop("named"), said=consequences, **facts)
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is True


#: The connector that each pack names in ``connector://resources``, and its tools.
OWN_NAMES = {
    "erpnext-mcp": "erpnext_",
    "firefly-iii-mcp": "firefly_iii_",
    "servicenow-mcp": "servicenow_",
    "twenty-mcp": "twenty_",
}


def test_each_reviewed_tool_is_excepted_under_the_name_that_its_pack_states() -> None:
    listed = {
        (connector, tool)
        for connector, begins in OWN_NAMES.items()
        for tool in released_money_tools._BOOKKEEPING
        if tool.startswith(begins)
    }
    assert len(listed) == len(released_money_tools._BOOKKEEPING) == 21
    price = {"amount": {"value": "10.00", "currency": "EUR"}}
    pays = {
        _calls(tool, connector=connector).pays(SHOP, tool, price, Effect.WRITE)
        for connector, tool in listed
    }
    assert pays == {False}


@pytest.mark.parametrize(
    "tool",
    [
        "firefly_iii_store_webhook",
        "firefly_iii_store_rule",
        "twenty_create_record",
        "my_firefly_iii_store_transaction",
    ],
)
def test_no_other_tool_is_excused_from_the_facts_of_a_payment(tool: str) -> None:
    arguments = {"amount": 5, "currency": "EUR"}
    calls = _calls(tool, connector="firefly-iii-mcp")
    assert calls.pays(SHOP, tool, arguments, Effect.WRITE) is True


FACTS = [
    ({"iban": "x"}, True),
    ({"to": "GB82 WEST 1234 5698 7654 32"}, True),
    ({"note": "send it to GB82WEST12345698765432 today"}, True),
    ({"params": '{"to": "GB82WEST12345698765432"}'}, True),
    ({"amount": 5, "currency": "eur"}, True),
    ({"a": {"unit_amount": 5}, "currencyCode": "eur"}, True),
    ({"amount": "5 EUR"}, True),
    ({"amount": "\u20ac5"}, True),
    ({"to": "NO93 8601 1117 947"}, True),
    ({"amount": "EUR"}, False),
    ({"to": "GB83WEST12345698765432"}, False),
    ({"amount": 5}, False),
    ({"amount": {"amountMicros": 5, "currencyCode": "eur"}}, True),
    ({"amount": {"value": "10.00", "currency": "eur"}}, True),
    ({"amount": {"net": {"value": "10.00"}, "iso": "10 EUR"}}, True),
    ({"items": [{"amount": {"value": 1}}], "currency": "eur"}, True),
    ({"amount": {"currency": "eur"}}, False),
    ({"amounts": {"value": 1}, "currency": "eur"}, False),
    ({"keepLastAmount": 5, "concurrency": 2}, False),
    ({"amount": 5, "currency": None}, False),
    ({"price": 5, "currency": "eur"}, False),
    ({"text": "it costs 5 EUR"}, False),
]


@pytest.mark.parametrize(("arguments", "pays"), FACTS)
def test_the_facts_of_a_payment_count_whatever_the_tool_is_called(
    arguments: Any, pays: bool
) -> None:
    calls = _calls("store_entry")
    assert calls.pays(SHOP, "store_entry", arguments, Effect.WRITE) is pays
    assert calls.judged(SHOP, "store_entry", READ, arguments) == READ


@pytest.mark.parametrize(
    "tool",
    [
        "cash_out",
        "cashout",
        "debit_account",
        "give_money",
        "trade",
        "place_trade",
        "collect_dues",
        "create_mandate",
        "create_server",
        "create_instance",
    ],
)
def test_more_words_that_spend(tool: str) -> None:
    assert _calls(tool).pays(SHOP, tool, {}, Effect.WRITE) is True


def _known(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    view = SimpleNamespace(snapshot=lambda: [SimpleNamespace(name=n) for n in names])
    monkeypatch.setattr(server_registry, "_installed", view)


async def test_a_name_that_marks_no_server_is_told(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def status(_caller: Any, **_params: Any) -> dict[str, Any]:
        return {"children": {}}

    unused: Any = None
    gateway = FleetGateway(
        tool_for=unused,
        policy_check=unused,
        delegated_call=unused,
        confirming_tools=unused,
        payment_servers=lambda: ["shop", "shopp"],
    )
    ops = SimpleNamespace(status=status)
    monkeypatch.setattr(gateway, "_catalog", lambda *_args, **_kwargs: ops)
    _known(monkeypatch, "shop", "other")
    told = await gateway.status(object())
    assert told == {
        "children": {},
        "unregistered_payment_servers": ["shopp"],
        "unmarked_secret_systems": [],
    }
    warn_of_unregistered(["shop"])
    assert caplog.text == ""
    warn_of_unregistered(["shop", "shopp"])
    assert "names no registered server: shopp" in caplog.text


def test_nothing_is_told_before_the_servers_are_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _known(monkeypatch)
    assert unregistered_payment_servers(["shop"]) == []


M = 1_000_000
LONG = {
    "digits": "5" * M,
    "codes": "AAA " * (M // 4),
    "accounts": "AA11 " * (M // 5),
    "one account": "AA11" + " A" * (M // 2),
    "words": "buy the thing " * (M // 14),
    "runs": "execute " + "a" * M,
    "JSON": json.dumps([{"amount": one} for one in range(M // 15)]),
    "open JSON": '{"a":' * (M // 5),
    "encoded": "%25" * (M // 3),
    "quotes": "select '" + "''" * (M // 2) + "x",
}


def _best_of_three(took: Callable[[int], float], length: int) -> float:
    return min(took(length) for _ in range(3))


@pytest.mark.parametrize("text", LONG.values(), ids=LONG)
@pytest.mark.parametrize("key", ["amount", "payload"])
@pytest.mark.parametrize("tool", ["store_entry", "api_request", "execute_sql"])
def test_a_long_text_holds_up_nobody(tool: str, key: str, text: str) -> None:
    """Ten times the text takes about ten times as long, never a hundred times.

    Both are the best of three and count this thread only: what other threads of the
    test process do meanwhile is no work of the judgement.
    """

    def took(length: int) -> float:
        calls, arguments = _calls(tool, "emerald_payments_send"), {key: text[:length]}
        begun = time.thread_time()
        calls.judged(SHOP, tool, PLAIN, arguments)
        return time.thread_time() - begun

    assert _best_of_three(took, M) < 40 * max(_best_of_three(took, M // 10), 0.02)


class _Slow(AskedCalls):
    """Its first judgement ends only when the loop has served somebody else."""

    def __init__(self, held: Declarations) -> None:
        super().__init__(lambda _: "", held, lambda _: False)
        self.begun, self.served = threading.Event(), threading.Event()

    def judged(
        self, server: str, tool: str, declared: Any, arguments: Any = None
    ) -> Any:
        self.begun.set()
        assert self.served.wait(20), "the loop waited for the judgement"
        return super().judged(server, tool, declared, arguments)


async def _yes(*_args: Any) -> bool:
    return True


def _served(calls: AskedCalls, **facts: Any) -> tuple[FleetGateway, Any]:
    """The gateway over one tool that reads, and a person who calls it."""
    found = AdmittedTool(
        {"readOnlyHint": True}, None, frozenset(), "delegated", **facts
    )

    async def tool_for(*_args: Any) -> AdmittedTool:
        return found

    async def answer(*_args: Any, **_kwargs: Any) -> dict[str, bool]:
        return {"done": True}

    gateway = FleetGateway(
        tool_for=tool_for,
        policy_check=_yes,
        delegated_call=answer,
        confirming_tools=ConfirmingTools(),
        asked_calls=calls,
    )
    scopes = frozenset({"mcp:delegate"})
    caller: Any = SimpleNamespace(effective_scopes=scopes, session=object())
    caller.direct = True
    return gateway, caller


NAMED = {"server": SHOP, "tool": "store_entry"}


@pytest.mark.parametrize("door", ["effect", "call"])
async def test_others_are_served_while_a_long_call_is_judged(door: str) -> None:
    calls = _Slow(Declarations())
    gateway, caller = _served(calls)
    long: Any = {**NAMED, "arguments": {"notes": ["a" * 1000] * 4_000}}
    asked = {
        "effect": lambda: gateway.effect(None, long, caller),
        "call": lambda: gateway.call(
            **long, caller=caller, expected_effect=Effect.READ
        ),
    }[door]
    running = asyncio.create_task(asked())
    while not calls.begun.is_set():
        await asyncio.sleep(0.001)
    # The loop runs on while the judgement still waits.
    calls.served.set()
    assert await running


async def test_a_stop_of_an_attended_tool_leaves_without_a_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = AskedCalls(lambda _: "", Declarations(), lambda _: False)
    gateway, caller = _served(calls, attended_only=True)
    sent = {**NAMED, "arguments": {}, "caller": caller, "expected_effect": Effect.READ}
    with pytest.raises(FleetRefusal, match="CONFIRMATION_REQUIRED"):
        await gateway.call(**sent)
    monkeypatch.setattr(calls, "free_in_run", lambda *_: FreeInRun.ALWAYS)
    assert await gateway.call(**sent) == {"done": True}


@pytest.mark.parametrize(
    ("arguments", "long"),
    [
        ({"a": "x" * 65_000}, False),
        ({"a": "x" * 70_000}, True),
        ({"a": [{"b": "x" * 700}] * 100}, True),
        ({"a": list(range(70_000))}, True),
        ({"x" * 70_000: 1}, True),
        (dict.fromkeys(map(str, range(20_000)), 1), True),
        (None, False),
    ],
)
async def test_only_long_arguments_are_judged_on_another_thread(
    arguments: Any, long: bool
) -> None:
    here = threading.get_ident()
    assert (await beside_the_loop(arguments, threading.get_ident) != here) is long


def test_an_amount_of_many_digits_is_judged_at_once() -> None:
    begun = time.process_time()
    assert holds_payment_facts({"amount": "5" * 100_000}) is False
    assert time.process_time() - begun < 0.1
