"""What the engine holds of every pack, from one answer (ARBORA-FLEET-R041.28).

A start compares each connector with the engine. One read answers for the whole fleet, and
each row is used once: whoever compares later, after a write, reads the state again.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from types import SimpleNamespace
from typing import Any

__all__ = ["PackOverview", "read_overview"]

logger = logging.getLogger(__name__)


async def _pages(client: Any, tenant_id: str, graph: str) -> AsyncIterator[Any]:
    request: dict[str, Any] | None = {"tenant_id": tenant_id}
    while request is not None:
        op = {"op": {"op": "overview", "request": request}}
        page = await client._send("ConnectorPack", op, graph)
        yield page
        after = page.get("next")
        request = {"tenant_id": tenant_id, "after": after} if after else None


def _status(held: Mapping[str, Any] | None) -> Any:
    """What the engine holds of one pack, in the form of a single status read.

    One that the engine can not read counts as absent, so it is imported again.
    """
    if held is None:
        return SimpleNamespace(head=None, projection=SimpleNamespace(), approved=False)
    return SimpleNamespace(
        head=SimpleNamespace(
            binding_revision=int(held["binding_revision"]),
            pack_digest=str(held["pack_digest"]),
            content_digest=str(held["content_digest"]),
        ),
        projection=SimpleNamespace(**held["projection"]),
        approved=bool(held["approved"]),
    )


async def read_overview(client: Any, tenant_id: str, graph: str) -> dict[str, Any]:
    """The state of every pack by connector."""
    found: dict[str, Any] = {}
    async for page in _pages(client, tenant_id, graph):
        found |= {
            str(row["connector"]): _status(row.get("held"))
            for row in page["connectors"]
        }
    return found


class PackOverview:
    """The rows of one pass; each is given out once."""

    def __init__(self) -> None:
        self._asked: asyncio.Task[dict[str, Any]] | None = None

    def ask(self, client: Any, tenant_id: str, graph: str) -> None:
        """Ask the engine now; the comparisons wait for this one answer."""
        self._asked = asyncio.create_task(read_overview(client, tenant_id, graph))

    async def take(self, connector: str) -> Any | None:
        """The state of one pack; ``None`` when it has to be read alone."""
        if self._asked is None:
            return None
        try:
            rows = await asyncio.shield(self._asked)
        except Exception:  # each connector then reads its own state
            logger.warning("the overview of the packs is not readable", exc_info=True)
            self._asked = None
            return None
        return rows.pop(connector, None)

    def close(self) -> None:
        """The pass is over; what it did not use is old."""
        if self._asked is not None:
            self._asked.cancel()
            self._asked = None
