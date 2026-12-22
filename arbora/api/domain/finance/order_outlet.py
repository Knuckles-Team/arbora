"""The order outlet guard (ARBORA-DATA-MARKET-R007.8).

A recommendation reaches an order only as a staged proposal (``market.order.stage``, R007.7)
that a human confirms (R070). A tool that moves money is known by what the admitted
connector declares it to be (a money capability); the releases that declare nothing yet are
listed by tool name. The host admits exactly one call to it: a paper submit made by the paper
order door. A cancel is a write capability of its own. Any other call through the governed
fleet call refuses ``ORDER_OUTLET_CLOSED``. A new path that places an order therefore fails
closed instead of bypassing the stage door.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType
from typing import Any

from arbora.api.domain.finance.venue_capabilities import ORDERS_SUBMIT
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.capability_definitions import MONEY_CAPABILITIES, may_move_money

__all__ = [
    "OrderOutletClosed",
    "guard_child_call",
    "moves_money",
    "paper_order_scope",
]

_ALWAYS: frozenset[str] = frozenset()
#: The tools that move money in connector releases from before the capability declaration,
#: and the ``action`` values that move none. Those releases declare no capability, and some
#: call an order a plain write. A stop and a cancel are not here: they place nothing.
_RELEASED_MONEY_TOOLS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "emerald_orders": frozenset({"status", "cancel", "halt"}),
        "emerald_orders_submit": _ALWAYS,
        "emerald_orders_resume": _ALWAYS,
        "emerald_payments_send": _ALWAYS,
        "emerald_strategy": frozenset({"backtest", "list", "export"}),
        "emerald_strategy_promote": _ALWAYS,
        "emerald_x402": frozenset({"preview", "skill_freshness"}),
        "emerald_x402_pay": _ALWAYS,
        "emerald_xrpl_amm_swap": _ALWAYS,
        "emerald_xrpl_escrow_create": _ALWAYS,
        "emerald_xrpl_escrow_refuse": _ALWAYS,
        "emerald_xrpl_escrow_release": _ALWAYS,
        "emerald_xrpl_offer_create": _ALWAYS,
        "emerald_xrpl_send_rlusd": _ALWAYS,
        "emerald_xrpl_send_xrp": _ALWAYS,
        "emerald_xrpl_sign": _ALWAYS,
        "emerald_xrpl_trust_raise": _ALWAYS,
        "emerald_xrpl_trust_remove": _ALWAYS,
        "emerald_xrpl_trust_set": _ALWAYS,
        "wallet_operation_apply": _ALWAYS,
    }
)


class OrderOutletClosed(OperationRefused):
    """A call to the venue order tool that is not a cancel or the paper door's submit."""

    def __init__(self, reason: str) -> None:
        super().__init__("ORDER_OUTLET_CLOSED", {"reason": reason})


_in_paper_door: ContextVar[bool] = ContextVar("paper_order_door", default=False)


@contextmanager
def paper_order_scope() -> Iterator[None]:
    """Mark the calls made inside as the paper order door's own submit."""
    token = _in_paper_door.set(True)
    try:
        yield
    finally:
        _in_paper_door.reset(token)


def _declared_capabilities(declarations: Any, server: str) -> dict[str, set[str]]:
    """Tool name -> its capability ids, from the admitted connector's own declaration."""
    if declarations is None or declarations.deployed_pack(server) is None:
        return {}
    declared = declarations.declaration_of(server) or {}
    rows = declared.get("capabilities")
    found: dict[str, set[str]] = {}
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, Mapping) and row.get("tool") and row.get("id"):
            found.setdefault(str(row["tool"]), set()).add(str(row["id"]))
    return found


def _released_money_call(tool: str, arguments: Any) -> bool:
    """Whether an undeclared ``tool`` is one of a release that moves money by it."""
    action = arguments.get("action") if isinstance(arguments, Mapping) else None
    return str(action) not in _RELEASED_MONEY_TOOLS[tool]


def moves_money(
    declarations: Any, server: str, tool: str, arguments: Any = None
) -> bool:
    """Whether the declared tool places or changes an order or moves funds.

    A tool is money when its connector declares it under a money capability, or under one
    that core does not know. One such capability is enough. A tool the
    connector leaves unclassified counts as money when the same connector declares any
    money capability and the tool is not declared read-only: a connector that moves
    money cannot hide a write by leaving it out. The tools of releases that
    declare no capability at all are known by their names, on any server.
    """
    capabilities = _declared_capabilities(declarations, server)
    if tool in capabilities:
        return may_move_money(*capabilities[tool])
    if tool in _RELEASED_MONEY_TOOLS:
        return _released_money_call(tool, arguments)
    return _hides_a_write(declarations, server, tool, capabilities)


def _hides_a_write(
    declarations: Any, server: str, tool: str, capabilities: Mapping[str, set[str]]
) -> bool:
    """Whether a connector that moves money leaves ``tool`` out and it is no read."""
    if MONEY_CAPABILITIES.isdisjoint(set().union(*capabilities.values())):
        return False
    return declarations.effect_class(server, tool) != "read_only"


def guard_child_call(declarations: Any, server: str, tool: str, arguments: Any) -> None:
    """Refuse a money tool call that is not the paper door's own submit.

    A cancel places nothing: its connector declares it as the order-cancel
    capability, which is not a money capability, so it is never refused here.
    The submit is admitted only inside the paper door, by what the connector
    declared the tool to be, never by an argument the caller sends.
    """
    if not moves_money(declarations, server, tool, arguments):
        return
    declared = _declared_capabilities(declarations, server).get(tool)
    if declared == {ORDERS_SUBMIT} and _in_paper_door.get():
        return
    raise OrderOutletClosed(
        "arbora places no orders and sends no payments in this version; it prepares them, "
        "and you carry them out at the exchange or the bank"
    )
