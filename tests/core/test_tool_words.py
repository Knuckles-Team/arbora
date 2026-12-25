"""Which tool names are about spending money or do what their arguments say (R918.29)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

import pytest

from arbora.core.call_texts import UNREADABLE, decoded
from arbora.core.tool_words import (
    carries_spending,
    choices_in,
    has_other_sense,
    named_as_general,
    named_as_spending,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

#: What a review tried to get past the net.
SPENDING: tuple[tuple[str, Mapping[str, Any]], ...] = (
    *((name, {}) for name in (
        "buy_credits", "add_credit", "top-up", "topUp", "TopUpWallet", "BUYCredits",
        "upgrade_plan", "change_plan", "raise_limit", "increase_quota", "set_budget",
        "transfer_funds", "send_transaction", "send_eth", "swap_tokens", "withdraw",
        "deposit", "charge_customer", "create_charge", "refund", "place_order",
        "place_bid", "register_domain", "book_flight", "add_license", "kaufen",
        "abo_verlaengern", "prepaid_reload", "renewals_run", "invoices_pay_all",
        "raise_spending_limit", "sendUSDC", "cancel_and_rebuy", "sell", "execute_trade", "sign_tx",
        "send_tx", "fund_wallet", "add_funds", "upgrade_account", "status_upgrade",
        "acquire_license", "autopay", "payroll_run", "bridge_assets", "mint_nft",
        "accept_quote", "accept_offer", "sign_contract", "open_position",
        "approve_allowance", "reserve_instance", "bridge_tokens",
        "k8s_update_resource_quota",
    )),
    ("account", {"op": "buy_credits"}),
    ("account", {"command": "purchase"}),
    ("account", {"tool": "buy"}),
    ("account", {"params": {"action": "buy"}}),
    ("batch", {"operations": [{"action": "purchase"}]}),
    ("account", {"operation": ["buy"]}),
    ("account", {"action": {"name": "buy"}}),
    ("account", {"Action": "buy"}),
    ("run_command", {"command": "aws reserved purchase"}),
    ("account", {"operation_name": "buy"}),
    ("account", {"action_type": "purchase"}),
    ("account", {"type": "payment"}),
    ("account", {"mode": "buy"}),
    ("account", {"params_json": '{"action": "buy"}'}),
    ("account", {"a": {"b": {"c": {"d": {"e": {"f": "deep"}}}}}}),
    ("account", MappingProxyType({"o": MappingProxyType({"x": ({"op": "pay"},)})})),
)  # fmt: skip


@pytest.mark.parametrize(("tool", "arguments"), SPENDING, ids=lambda item: str(item))
def test_a_tool_or_operation_named_after_spending_is_known(
    tool: str, arguments: Any
) -> None:
    assert named_as_spending(tool, arguments)


@pytest.mark.parametrize(
    "tool",
    [
        "api_request",
        "graphql",
        "run_command",
        "browser_click",
        "call_tool",
        "run_query",
        "query_db",
        "cypher",
        "gql",
        "http_post",
        "send_request",
        "run_python",
        "run_code",
        "kubectl_apply",
        "terraform_apply",
        "playbook_run",
        "call_service",
        "use_tool",
        "rpc",
        "run_workflow",
        "click",
        "navigate",
        "multicall",
        "runWorkflow",
        "run_job",
        "trigger_pipeline",
        "helm_install",
        "docker_run",
        "lambda_invoke",
        "sparql_update",
        "terraform_destroy",
        "fetch_url",
        "type_text",
    ],  # fmt: skip
)
def test_a_tool_that_does_what_its_arguments_say_is_known(tool: str) -> None:
    assert named_as_general(tool)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("delete_note", {"text": "buy milk", "title": "order"}),
        ("send_message", {}),
        ("set_title", {"method": "POST"}),
        ("update_plan_step", {"state": "paid"}),
        ("upgrade_package", {}),
        ("create_network_bridge", {}),
        ("mint_token", {}),
        ("add_account", {}),
        ("account", {"params_json": "not json, buy milk"}),
        ("account", {"body": '{"text": "buy milk"}'}),
    ],
)
def test_other_work_asks_nobody_because_of_a_word(tool: str, arguments: Any) -> None:
    assert not named_as_spending(tool, arguments)


@pytest.mark.parametrize(
    "tool",
    [
        "cancel_workflow_run",
        "send_message",
        "clickup_create_task",
        "get_api_key",
        "get_job_run",
        "start_print_job",
        "create_pipeline",
    ],
)
def test_a_tool_with_such_a_word_in_another_place_is_not_general(tool: str) -> None:
    assert not named_as_general(tool)


@pytest.mark.parametrize(
    ("arguments", "count"),
    [
        ({"action": "cancel"}, 1),
        ({"action": "cancel", "order_id": "7", "side": "buy"}, 1),
        ({"action": "cancel", "operation": "buy"}, 2),
        ({"action": "cancel", "a": [{"b": {"Op": "x"}}]}, 2),
        ({"action": "cancel", "params_json": '{"tool": "buy"}'}, 2),
        ({"id": 1}, 0),
        (None, 0),
    ],
)
def test_the_arguments_that_choose_are_counted(arguments: Any, count: int) -> None:
    assert choices_in(arguments) == count


def test_the_table_of_other_senses_holds_whole_tool_names_that_need_it() -> None:
    from arbora.core.tool_words import _OTHER_SENSE

    for tool in _OTHER_SENSE:
        assert tool.count("_") >= 1, tool
        assert named_as_spending(tool, {}), f"{tool} needs no entry"


def test_another_sense_of_a_word_holds_for_the_exact_tool_only() -> None:
    assert has_other_sense("edge_update_rate_limit_rule")
    assert has_other_sense("Edge-Update-Rate-Limit-Rule")
    assert not has_other_sense("rebuy_edge_update_rate_limit_rule")
    assert not has_other_sense("edge_update_rate_limit_rule_and_rebuy")


def test_an_address_is_read_as_often_as_it_is_encoded() -> None:
    assert decoded("a%252520b") == "a b"
    assert carries_spending("api_request", {"path": "/v1/pay%25256futs"}) is True
    assert decoded("%" + "25" * 9 + "20") == UNREADABLE
