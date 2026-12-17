"""The served operations that move money (ARBORA-OPS-R918.2)."""

from __future__ import annotations

__all__ = ["MONEY_OPERATIONS"]

#: Served operations that place, change or confirm an order, a position or a wallet
#: operation. A plan for one needs an approver's decision whatever its effect says.
MONEY_OPERATIONS = frozenset(
    {
        "orders.change",
        "positions.change",
        "wallet.operate",
        "market.order.confirm",
        "order.proposal.confirm",
    }
)
