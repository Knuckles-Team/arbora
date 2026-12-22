"""The money tools of connector releases that do not declare them (ARBORA-DATA-MARKET-R007.8).

A release from before the capability declaration names no capability, and some call an order
a plain write or a checkout a read. This table names those tools. It holds on every server,
because a server can state another connector than it is.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

__all__ = ["asks_as_money", "refused_as_money"]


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
        "erpnext_create_payroll_entry": _ASKS,
        "erpnext_submit_salary_slips": _ASKS,
        "wallet_operation_apply": _REFUSED,
    }
)


def _released(tool: str) -> _Tool | None:
    """The row of ``tool``, whatever its case, its dashes and the server before its name."""
    name = "_" + tool.lower().replace("-", "_").replace(".", "_")
    return next(
        (row for known, row in _RELEASED.items() if name.endswith("_" + known)), None
    )


def _moves(row: _Tool, arguments: Any) -> bool:
    action = arguments.get("action") if isinstance(arguments, Mapping) else None
    return str(action) not in row.free


def refused_as_money(tool: str, arguments: Any) -> bool:
    """Whether the call places an order or sends money through a released connector."""
    row = _released(tool)
    return row is not None and row.refused and _moves(row, arguments)


def asks_as_money(tool: str, arguments: Any) -> bool:
    """Whether the call asks one person each time, whatever its tool declares."""
    row = _released(tool)
    return row is not None and _moves(row, arguments)
