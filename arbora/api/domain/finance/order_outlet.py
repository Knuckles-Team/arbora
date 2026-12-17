"""The order outlet guard (ARBORA-DATA-MARKET-R007.8).

A recommendation reaches an order only as a staged proposal (``market.order.stage``, R007.7)
that a human confirms (R070). A tool that moves money is known by what the admitted connector declares it to be (a money
capability), never by a name. The host admits exactly two calls to it: a paper submit made
by the paper order door, and a cancel. Any other call through the governed fleet call refuses ``ORDER_OUTLET_CLOSED``. A new path that places an order
therefore fails closed instead of bypassing the stage door.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.capability_definitions import MONEY_CAPABILITIES

__all__ = [
    "ORDERS_TOOL",
    "VENUE_SERVER",
    "OrderOutletClosed",
    "guard_child_call",
    "moves_money",
    "paper_order_scope",
]


class OrderOutletClosed(OperationRefused):
    """A call to the venue order tool that is not a cancel or the paper door's submit."""

    def __init__(self, reason: str) -> None:
        super().__init__("ORDER_OUTLET_CLOSED", {"reason": reason})


VENUE_SERVER = "emerald-exchange"
ORDERS_TOOL = "emerald_orders"
#: Cancelling an open order places nothing; the venue publishes it on the same tool.
_ALWAYS_ADMITTED = frozenset({"cancel"})
_PAPER_ACTION = "submit"
_in_paper_door: ContextVar[bool] = ContextVar("paper_order_door", default=False)


@contextmanager
def paper_order_scope() -> Iterator[None]:
    """Mark the calls made inside as the paper order door's own submit."""
    token = _in_paper_door.set(True)
    try:
        yield
    finally:
        _in_paper_door.reset(token)


def _declared_capabilities(declarations: Any, server: str) -> dict[str, str]:
    """Tool name -> capability id, from the admitted connector's own declaration."""
    if declarations is None or declarations.deployed_pack(server) is None:
        return {}
    declared = declarations.declaration_of(server) or {}
    rows = declared.get("capabilities")
    found: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, Mapping) and row.get("tool") and row.get("id"):
            found[str(row["tool"])] = str(row["id"])
    return found


def moves_money(declarations: Any, server: str, tool: str) -> bool:
    """Whether the declared tool places or changes an order or moves funds.

    A tool is money when its connector declares it under a money capability. A tool the
    connector leaves unclassified counts as money when the same connector declares any
    money capability and the tool is not declared read-only: a connector that moves
    money cannot hide a write by leaving it out. Nothing here names a connector.
    """
    capabilities = _declared_capabilities(declarations, server)
    if tool in capabilities:
        return capabilities[tool] in MONEY_CAPABILITIES
    if not MONEY_CAPABILITIES.intersection(capabilities.values()):
        return False
    return declarations.effect_class(server, tool) != "read_only"


def guard_child_call(declarations: Any, server: str, tool: str, arguments: Any) -> None:
    """Refuse a money tool call that is neither a cancel nor the paper door's submit."""
    if not moves_money(declarations, server, tool):
        return
    action = arguments.get("action") if isinstance(arguments, Mapping) else None
    if action in _ALWAYS_ADMITTED:
        return
    if action == _PAPER_ACTION and _in_paper_door.get():
        return
    raise OrderOutletClosed(
        "an order is staged with market.order.stage and confirmed by a human"
    )
