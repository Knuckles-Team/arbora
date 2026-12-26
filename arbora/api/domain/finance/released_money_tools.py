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

from arbora.core.call_texts import told_by
from arbora.core.tool_names import row_of
from arbora.core.tool_words import DOCUMENT_KIND

__all__ = [
    "asks_as_money",
    "asks_or_refuses",
    "books_a_document",
    "orders_or_transfers",
    "is_stop",
    "keeps_books",
    "moves_nothing",
    "refused_as_money",
]


@dataclass(frozen=True, slots=True)
class _Tool:
    #: Places an order or sends money. Otherwise one person approves each call.
    refused: bool = True
    #: The ``action`` values that move nothing: a stop, a cancel and the reads.
    free: frozenset[str] = frozenset()
    #: Those of them that only stop or cancel.
    stops: frozenset[str] = frozenset()


_REFUSED, _ASKS = _Tool(), _Tool(refused=False)
_RELEASED: Mapping[str, _Tool] = MappingProxyType(
    {
        "craft_suite_moderator_add_banked_balance_to_wallet_handler": _ASKS,
        "craft_suite_stripe_create_checkout_session_json_handler": _ASKS,
        "emerald_exchange_merge_positions": _REFUSED,
        "emerald_exchange_submit_order": _REFUSED,
        "emerald_merge_positions": _REFUSED,
        "emerald_orders": _Tool(
            free=frozenset({"status", "cancel", "halt"}),
            stops=frozenset({"cancel", "halt"}),
        ),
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
        # Signs a transaction and pays its fee, so a person is asked each time.
        "emerald_xrpl_offer_cancel": _ASKS,
        "emerald_xrpl_offer_create": _REFUSED,
        "emerald_xrpl_send_rlusd": _REFUSED,
        "emerald_xrpl_send_xrp": _REFUSED,
        "emerald_xrpl_sign": _REFUSED,
        "emerald_xrpl_trust_raise": _REFUSED,
        "emerald_xrpl_trust_remove": _REFUSED,
        "emerald_xrpl_trust_set": _REFUSED,
        # A new account on the ledger may need a funded reserve.
        "emerald_xrpl_wallet_create": _ASKS,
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


#: The kinds of ERPNext document that move no money and lead none elsewhere. Every other
#: kind counts as a payment: a loan, a bank account and a script pay as well.
_HARMLESS_DOCUMENTS = frozenset(
    {"Address", "Contact", "Customer", "Event", "Lead", "Note", "ToDo"}
)


#: Reviewed one by one: each writes a figure down in its own system, and no bank, provider
#: or exchange acts on it. A tool for any record, a rule and a webhook are left out, because
#: their arguments can make something else act.
_BOOKKEEPING = frozenset(
    {
        "erpnext_create_opportunity_from_lead",
        "firefly_iii_delete_bill",
        "firefly_iii_store_account",
        "firefly_iii_store_bill",
        "firefly_iii_store_budget",
        "firefly_iii_store_budget_limit",
        "firefly_iii_store_piggy_bank",
        "firefly_iii_store_recurrence",
        "firefly_iii_store_transaction",
        "firefly_iii_update_account",
        "firefly_iii_update_bill",
        "firefly_iii_update_budget",
        "firefly_iii_update_budget_limit",
        "firefly_iii_update_piggy_bank",
        "firefly_iii_update_recurrence",
        "firefly_iii_update_transaction",
        "servicenow_insert_cost_plans",
        "twenty_create_company",
        "twenty_create_opportunity",
        "twenty_update_company",
        "twenty_update_opportunity",
    }
)


#: Tools that do nothing but stop or cancel.
_BRAKES = frozenset(
    {
        "emerald_orders_cancel",
        "emerald_orders_halt",
        "emerald_payments_halt",
        "emerald_xrpl_halt",
    }
)


#: What a stop may say, by the signatures of the released connectors. Any other argument
#: could be read as an order by a later release, so with it the call is an ordinary one.
_OF_A_BRAKE = frozenset({"reason", "idempotency_key", "order_id", "symbol"})


def _moves(row: _Tool, arguments: Any) -> bool:
    action = arguments.get("action") if isinstance(arguments, Mapping) else None
    return not _is_one_of(action, row.free)


def _is_one_of(action: Any, free: frozenset[str]) -> bool:
    """Exactly one of the texts; a list or a text with a blank is another value."""
    return isinstance(action, str) and action in free


def refused_as_money(tool: str, arguments: Any) -> bool:
    """Whether the call places an order or sends money through a released connector."""
    row = row_of(tool, _RELEASED)
    return row is not None and row.refused and _moves(row, arguments)


def asks_as_money(tool: str, arguments: Any) -> bool:
    """Whether the call asks one person each time, whatever its tool declares."""
    row = row_of(tool, _RELEASED)
    return row is not None and _moves(row, arguments)


def asks_or_refuses(tool: str) -> bool:
    """Whether the table names the tool, whatever a call of it does."""
    return row_of(tool, _RELEASED) is not None


def orders_or_transfers(tool: str) -> bool:
    """Whether the table names the tool as one that places an order or sends money."""
    row = row_of(tool, _RELEASED)
    return row is not None and row.refused


def books_a_document(arguments: Any) -> bool:
    """Whether a tool for any document may pay: each kind that it names has to be harmless.

    A call that names none, or one that is written in another way, counts as a payment.
    """
    told = told_by(arguments, everything=True)
    kinds = [one.value for one in told if one.key in DOCUMENT_KIND | {""}]
    return not kinds or any(kind not in _HARMLESS_DOCUMENTS for kind in kinds)


def keeps_books(connector: str, tool: str) -> bool:
    """Whether the tool only writes a figure down and is the connector's own.

    The released tools begin with the name of their connector, so another connector that
    states its own name can not borrow one.
    """
    own = connector.removesuffix("-mcp").replace("-", "_")
    return all((own, tool.startswith(f"{own}_"), tool in _BOOKKEEPING))


def is_stop(tool: str, arguments: Any) -> bool:
    """Whether the call is one of the reviewed stops, and can be nothing else.

    It has to be the very name of a brake, or exactly a stopping action of a reviewed tool,
    with arguments from a fixed list and nothing else.
    """
    name = tool.lower().replace("-", "_")
    given = arguments if isinstance(arguments, Mapping) else {}
    if name in _BRAKES:
        return _says_only(arguments, _OF_A_BRAKE)
    stops = _RELEASED.get(name, _ASKS).stops
    chosen = _is_one_of(given.get("action"), stops)
    return chosen and _says_only(arguments, _OF_A_BRAKE | {"action"})


def _says_only(arguments: Any, allowed: frozenset[str]) -> bool:
    """Only plain texts and numbers, under the allowed names."""
    if not isinstance(arguments, Mapping):
        return arguments is None
    plain = (isinstance(value, (str, int, type(None))) for value in arguments.values())
    return allowed.issuperset(arguments) and all(plain)


def moves_nothing(tool: str, arguments: Any) -> bool:
    """Whether the table knows this very tool and action as a stop, a cancel or a read.

    It makes a call milder, so a longer name that only ends the same is not known.
    """
    row = _RELEASED.get(tool.lower().replace("-", "_"))
    return row is not None and not _moves(row, arguments)
