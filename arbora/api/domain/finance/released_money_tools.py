"""The money tools of connector releases that do not declare them (ARBORA-DATA-MARKET-R007.8).

A release from before the capability declaration names no capability, and some call an order
a plain write or a checkout a read. This table names those tools. It holds on every server,
because a server can state another connector than it is.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from arbora.core.tool_names import row_of

__all__ = ["asks_as_money", "named_as_spending", "refused_as_money"]


@dataclass(frozen=True, slots=True)
class _Tool:
    #: Places an order or sends money. Otherwise one person approves each call.
    refused: bool = True
    #: The ``action`` values that move nothing: a stop, a cancel and the reads.
    free: frozenset[str] = frozenset()


_REFUSED, _ASKS = _Tool(), _Tool(refused=False)
_RELEASED: Mapping[str, _Tool] = MappingProxyType(
    {
        "craft_suite_moderator_add_banked_balance_to_wallet_handler": _ASKS,
        "craft_suite_stripe_create_checkout_session_json_handler": _ASKS,
        "emerald_exchange_merge_positions": _REFUSED,
        "emerald_exchange_submit_order": _REFUSED,
        "emerald_merge_positions": _REFUSED,
        "emerald_orders": _Tool(free=frozenset({"status", "cancel", "halt"})),
        "emerald_orders_resume": _REFUSED,
        "emerald_orders_submit": _REFUSED,
        "emerald_payments_send": _REFUSED,
        "emerald_strategy": _Tool(free=frozenset({"backtest", "list", "export"})),
        "emerald_strategy_promote": _REFUSED,
        "emerald_submit_order": _REFUSED,
        "emerald_x402": _Tool(free=frozenset({"preview", "skill_freshness"})),
        "emerald_x402_pay": _REFUSED,
        "emerald_xrpl_amm_swap": _REFUSED,
        "emerald_xrpl_escrow_create": _REFUSED,
        "emerald_xrpl_escrow_refuse": _REFUSED,
        "emerald_xrpl_escrow_release": _REFUSED,
        "emerald_xrpl_offer_create": _REFUSED,
        "emerald_xrpl_send_rlusd": _REFUSED,
        "emerald_xrpl_send_xrp": _REFUSED,
        "emerald_xrpl_sign": _REFUSED,
        "emerald_xrpl_trust_raise": _REFUSED,
        "emerald_xrpl_trust_remove": _REFUSED,
        "emerald_xrpl_trust_set": _REFUSED,
        # These two reach payroll and payments by their arguments.
        "erpnext_call_method": _ASKS,
        "erpnext_run_document_method": _ASKS,
        "erpnext_assign_salary_structure": _ASKS,
        # Pays nothing itself; it decides where money goes later.
        "erpnext_create_bank_account": _ASKS,
        "erpnext_create_payroll_entry": _ASKS,
        "erpnext_create_salary_slips": _ASKS,
        "erpnext_submit_salary_slips": _ASKS,
        "postiz_reset_credits": _ASKS,
        "wallet_operation_apply": _REFUSED,
    }
)


#: Words of a tool that buys something or lets more money be spent: credits, a
#: subscription, its renewal, a spending limit. Some are also words of other work; there
#: the only effect is that a person looks at the call although the bypass is on.
_SPENDING = frozenset(
    {
        "autorenew", "autorenewal", "billing", "buy", "checkout", "credits", "donate",
        "invoice", "pay", "payment", "payments", "payout", "purchase", "purchases",
        "recharge", "renew", "renewal", "seat", "seats", "spend", "spending",
        "subscribe", "subscription", "subscriptions", "topup",
    }
)  # fmt: skip
#: Arguments with which one tool chooses among several operations.
_CHOOSES = ("action", "method", "operation")


def named_as_spending(tool: str, arguments: Any) -> bool:
    """Whether the name of the tool, or of the operation it is asked for, is about spending.

    For a tool that no table and no declaration names; it takes nothing back.
    """
    given = arguments if isinstance(arguments, Mapping) else {}
    text = " ".join((tool, *(str(given.get(name) or "") for name in _CHOOSES)))
    parts = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).lower()
    return not _SPENDING.isdisjoint(
        re.findall(r"[a-z]+", parts.replace("top_up", "topup"))
    )


def _moves(row: _Tool, arguments: Any) -> bool:
    action = arguments.get("action") if isinstance(arguments, Mapping) else None
    return str(action) not in row.free


def refused_as_money(tool: str, arguments: Any) -> bool:
    """Whether the call places an order or sends money through a released connector."""
    row = row_of(tool, _RELEASED)
    return row is not None and row.refused and _moves(row, arguments)


def asks_as_money(tool: str, arguments: Any) -> bool:
    """Whether the call asks one person each time, whatever its tool declares."""
    row = row_of(tool, _RELEASED)
    return row is not None and _moves(row, arguments)
