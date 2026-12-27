"""Which connectors have a tool that the reviewed table names for money (ARBORA-OPS-R918.72)."""

from __future__ import annotations

from typing import Any, NamedTuple

from arbora.api.domain.finance.released_money_tools import (
    asks_or_refuses,
    orders_or_transfers,
)

__all__ = ["MoneyTools"]


class _Read(NamedTuple):
    tools: tuple[str, ...]
    orders: bool
    listed: bool


class MoneyTools:
    """Reads the tools of each pack against the table once, and again when they change.

    A connector can name thousands of tools and each call to it asks, so a reading is kept.
    """

    __slots__ = ("_read",)

    def __init__(self) -> None:
        self._read: dict[str, _Read] = {}

    def has_orders(self, held: Any, server: str) -> bool:
        """Whether a tool of the pack places an order or sends money."""
        return self._of(held, server).orders

    def has_listed(self, held: Any, server: str) -> bool:
        """Whether the table names any tool of the pack."""
        return self._of(held, server).listed

    def _of(self, held: Any, server: str) -> _Read:
        tools = held.tools_of(server)
        kept = self._read.get(server)
        if kept is None or kept.tools != tools:
            kept = _Read(
                tools,
                any(map(orders_or_transfers, tools)),
                any(map(asks_or_refuses, tools)),
            )
            self._read[server] = kept
        return kept
