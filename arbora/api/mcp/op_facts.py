"""What ``find`` says about the operations of one registry, worked out once.

A registry never changes, so neither does the description of an operation. Search
needs a few words about each operation and the full description of the few that it
returns (ARBORA-HOST-R053).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterable
from typing import Any

from arbora.api.mcp.resolve import Descriptor

__all__ = ["OpFacts"]


class OpFacts:
    """The words for the search and the kept descriptions of one registry."""

    def __init__(
        self,
        registry: Iterable[Any],
        *,
        describe: Callable[[Any], dict[str, Any]],
        schema: Callable[[Any], dict[str, Any]],
    ) -> None:
        self._registry = registry
        self._describe, self._schema = describe, schema
        self._routes: dict[str, Descriptor] = {}
        self._described: dict[str, dict[str, Any]] = {}
        self._building: dict[str, threading.Lock] = {}

    def learn(self) -> None:
        """Read the words of all operations, before the first request needs them."""
        for op in self._registry:
            self.route(op)

    def route(self, op: Any) -> Descriptor:
        """What the search compares, and the names of the required parameters."""
        kept = self._routes.get(op.id)
        if kept is None:
            required = self._schema(op.params).get("required", ())
            kept = self._routes[op.id] = Descriptor(
                id=op.id,
                verb=op.verb.value,
                summary=op.summary,
                examples=tuple(op.examples),
                params_schema={"required": list(required)},
            )
        return kept

    async def described(self, ops: Iterable[Any]) -> list[dict[str, Any]]:
        """The full descriptions; one that nobody asked for yet is built off the loop."""
        asked = tuple(ops)
        missing = [op for op in asked if op.id not in self._described]
        if missing:
            await asyncio.to_thread(self._build, missing)
        return [dict(self._described[op.id]) for op in asked]

    def _build(self, ops: Iterable[Any]) -> None:
        for op in ops:
            # A second asker waits for the first one and does not do the work again.
            with self._building.setdefault(op.id, threading.Lock()):
                if op.id not in self._described:
                    self._described[op.id] = self._describe(op)
