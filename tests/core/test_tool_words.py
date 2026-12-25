"""Which tool names are about spending money or do what their arguments say (R918.29)."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from arbora.core.tool_words import has_other_sense, named_as_general, named_as_spending

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.29")

#: What a review tried to get past the net.
SPENDING: tuple[tuple[str, dict[str, Any]], ...] = (
    *((name, {}) for name in (
        "buy_credits", "add_credit", "top-up", "topUp", "TopUpWallet", "BUYCredits",
        "upgrade_plan", "change_plan", "raise_limit", "increase_quota", "set_budget",
        "transfer_funds", "send_transaction", "send_eth", "swap_tokens", "withdraw",
        "deposit", "charge_customer", "create_charge", "refund", "place_order",
        "place_bid", "register_domain", "book_flight", "add_license", "kaufen",
        "abo_verlaengern", "prepaid_reload", "renewals_run", "invoices_pay_all",
        "raise_spending_limit", "sendUSDC", "cancel_and_rebuy",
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
    ("account", MappingProxyType({"o": MappingProxyType({"x": ({"op": "pay"},)})})),
)  # fmt: skip


@pytest.mark.parametrize(("tool", "arguments"), SPENDING, ids=lambda item: str(item))
def test_a_tool_or_operation_named_after_spending_is_known(
    tool: str, arguments: Any
) -> None:
    assert named_as_spending(tool, arguments)


@pytest.mark.parametrize(
    "tool", ["api_request", "graphql", "run_command", "browser_click", "call_tool"]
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
    ],
)
def test_other_work_asks_nobody_because_of_a_word(tool: str, arguments: Any) -> None:
    assert not named_as_spending(tool, arguments)


def test_another_sense_of_a_word_holds_for_the_exact_tool_only() -> None:
    assert has_other_sense("emerald_orders_halt")
    assert has_other_sense("Emerald-Orders-Halt")
    assert not has_other_sense("rebuy_emerald_orders_halt")
    assert not has_other_sense("emerald_orders_halt_and_rebuy")
