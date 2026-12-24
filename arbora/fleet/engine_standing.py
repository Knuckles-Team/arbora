"""Whether the engine still holds a tool, asked at each call (ARBORA-FLEET-R101.41).

The kept catalog serves the lists. It may be minutes old, so it never decides alone about a
call: a tool or a connector that was withdrawn is refused at once, and a newer pack is read
before the call is judged. The importer binding of a connector says who may publish its next
pack. It takes no tool away, and most connectors have none, so no call depends on it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, NoReturn

from arbora.core.call_facts import shared_fact

__all__ = [
    "EngineStanding",
    "Held",
    "ToolStanding",
    "server_component",
    "tool_component",
]

logger = logging.getLogger(__name__)
#: How long one question to the engine may take; a call never waits longer for it.
ASK_TIMEOUT_S = 10.0
_PUBLISHED = "published"

#: The revisions of the tool's record and of its connector's record.
Held = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Component:
    """One record of the engine: its state and its revision."""

    lifecycle: str
    revision: int


@dataclass(frozen=True, slots=True)
class ToolStanding:
    """What the engine holds of one tool and of its connector now."""

    tool: Component | None
    server: Component | None

    def refusal(self) -> str:
        """Why no call of the tool is allowed; empty when the engine does not object.

        A connector without any record never had a pack; its tools ask a person.
        """
        if self.server is None:
            return ""
        if self.server.lifecycle != _PUBLISHED:
            return "the engine no longer holds the pack of the connector"
        if self.tool is not None and self.tool.lifecycle != _PUBLISHED:
            return "the engine no longer holds the tool"
        return ""

    def fits(self, held: Held | None) -> bool:
        """Whether a catalog that read these revisions shows the tool as it is now."""
        if self.tool is None or self.server is None:
            return held is None
        return held == (self.tool.revision, self.server.revision)


def server_component(server: str) -> str:
    """The engine's id of a connector's own record."""
    return f"mcp:{server}/mcp_server/{server}"


def tool_component(server: str, tool: str) -> str:
    """The engine's id of the record of one tool."""
    return f"mcp:{server}/tool/{tool}"


def _refuse(server: str, reason: str, retry_after_s: int | None = None) -> NoReturn:
    from arbora.api.invoke.pipeline import OperationRefused

    raise OperationRefused(
        "UNAVAILABLE",
        {"server": server, "retry_after_s": retry_after_s, "reason": reason},
    )


class EngineStanding:
    """Asks the engine about the tool of a call, and reads a changed catalog again."""

    def __init__(
        self,
        ask: Callable[[str, str], Awaitable[ToolStanding]],
        read_again: Callable[[], Awaitable[Any]],
    ) -> None:
        self._ask = ask
        self._read_again = read_again
        self._reading = asyncio.Lock()
        #: For each tool the standing after which the catalog was last read again.
        self._read_for: dict[tuple[str, str], ToolStanding] = {}

    async def _asked(self, server: str, tool: str) -> ToolStanding:
        try:
            async with asyncio.timeout(ASK_TIMEOUT_S):
                return await self._ask(server, tool)
        except Exception:
            logger.warning("the engine did not say whether %s is held", server)
            logger.debug("the question about %s failed", server, exc_info=True)
        _refuse(server, "the engine cannot be asked whether it still holds the tool", 5)

    async def current(
        self,
        server: str,
        tool: str,
        find: Callable[[], Awaitable[Any]],
        *,
        shared: bool = True,
    ) -> Any:
        """The item that ``find`` gives, once it is what the engine holds now.

        ``shared`` takes the answer that this invocation has already; the last check
        before the dispatch asks again.
        """

        async def ask() -> ToolStanding:
            return await self._asked(server, tool)

        now = await (shared_fact(("standing", server, tool), ask) if shared else ask())
        if reason := now.refusal():
            _refuse(server, reason)
        item = await find()
        if item is None or now.fits(item.held):
            return item
        item = await self._after_reading((server, tool), now, find)
        if item is None or item.held is None or now.fits(item.held):
            # Without a pack in the catalog the call has the rules of a tool without one.
            return item
        _refuse(server, "the pack of the connector is changing now", 5)

    async def _after_reading(
        self,
        name: tuple[str, str],
        now: ToolStanding,
        find: Callable[[], Awaitable[Any]],
    ) -> Any:
        """The item of a new read; calls that wait for the same read share it."""
        async with self._reading:
            item = await find()
            if (
                item is None
                or now.fits(item.held)
                or (item.held is None and self._read_for.get(name) == now)
            ):
                return item
            await self._read_again()
            self._read_for[name] = now
            return await find()
