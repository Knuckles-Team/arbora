"""The order outlet guard (ARBORA-DATA-MARKET-R007.8).

A recommendation reaches an order only as a staged proposal (``market.order.stage``, R007.7)
that a human confirms (R070). The venue order tool is the one place an order can be placed
or changed from the host, so the host admits exactly two calls to it: a paper submit made by
the paper order door, and a cancel. Any other call to the venue order tool through the
governed fleet call refuses ``ORDER_OUTLET_CLOSED``. A new path that places an order
therefore fails closed instead of bypassing the stage door.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused

__all__ = [
    "ORDERS_TOOL",
    "VENUE_SERVER",
    "OrderOutletClosed",
    "guard_child_call",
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


def guard_child_call(server: str, tool: str, arguments: Any) -> None:
    """Refuse a venue order-tool call that is neither a cancel nor the paper door's submit."""
    if server != VENUE_SERVER or tool != ORDERS_TOOL:
        return
    action = arguments.get("action") if isinstance(arguments, Mapping) else None
    if action in _ALWAYS_ADMITTED:
        return
    if action == _PAPER_ACTION and _in_paper_door.get():
        return
    raise OrderOutletClosed(
        "an order is staged with market.order.stage and confirmed by a human"
    )
