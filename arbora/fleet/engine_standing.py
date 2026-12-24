"""Whether the engine still holds a tool, prompt or resource, asked at each use.

The kept catalog serves the lists. It may be minutes old, so it never decides alone about a
use: what was withdrawn is refused at once, and a newer pack is read before the use is
judged (ARBORA-FLEET-R101.41). The engine's registration of the connector is the source of
truth for the administrator's switch, a failed release proof and a confirmation; what this
process keeps in memory is a copy (ARBORA-FLEET-R101.42). The importer binding of a connector says who may publish its next
pack. It takes nothing away, and most connectors have none, so no use depends on it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, NoReturn
from urllib.parse import quote

from arbora.core.call_facts import shared_fact

__all__ = [
    "EngineStanding",
    "Held",
    "Part",
    "Standing",
    "component_of",
    "or_unasked",
]

logger = logging.getLogger(__name__)
#: How long one question to the engine may take; a call never waits longer for it.
ASK_TIMEOUT_S = 10.0
_PUBLISHED = "published"

#: The revisions of a tool's record and of its connector's record. The first is 0 for a
#: prompt or a resource: only the rules of its connector decide about it.
Held = tuple[int, int]
#: The kind and the name under which a pack holds one tool, prompt, skill or resource.
Part = tuple[str, str]


@dataclass(frozen=True, slots=True)
class Component:
    """One record of the engine: its state and its revision."""

    lifecycle: str
    revision: int


@dataclass(frozen=True, slots=True)
class Standing:
    """What the engine holds of one part of a pack and of its connector now."""

    part: Component | None
    server: Component | None
    #: The text of the connector's registration; ``None`` when nothing was recorded.
    registration: str | None = field(default=None, compare=False)
    #: Why that registration allows no use of the connector.
    barred: str = ""

    def refusal(self) -> str:
        """Why no use is allowed; empty when the engine does not object.

        A connector without any record never had a pack; its tools ask a person.
        """
        return self.barred or self._taken_away()

    def _taken_away(self) -> str:
        if self.server is None:
            return ""
        if self.server.lifecycle != _PUBLISHED:
            return "the engine no longer holds the pack of the connector"
        if self.part is not None and self.part.lifecycle != _PUBLISHED:
            return "the engine no longer holds it"
        return ""

    def shows(self, item: Any) -> bool:
        """Whether a catalog that read these revisions shows the item as it is now."""
        if self.server is None or (item.kind == "tool" and self.part is None):
            return item.held is None
        own = self.part.revision if self.part and item.kind == "tool" else 0
        return bool(item.held == (own, self.server.revision))


def component_of(server: str, part: Part) -> str:
    """The engine's id of the record of one part of a connector's pack."""
    kind, name = part
    escaped = quote(name, safe="").replace("~", "%7E")
    return f"mcp:{server}/{kind}/{escaped}"


def _refuse(server: str, reason: str, retry_after_s: int | None = None) -> NoReturn:
    from arbora.api.invoke.pipeline import OperationRefused

    raise OperationRefused(
        "UNAVAILABLE",
        {"server": server, "retry_after_s": retry_after_s, "reason": reason},
    )


async def _anybody(_item: Any) -> None:
    """The caller has passed every check of rights already."""


class EngineStanding:
    """Asks the engine about what is used, and reads a changed catalog again."""

    def __init__(
        self,
        ask: Callable[[str, Part], Awaitable[Standing]],
        read_again: Callable[[], Awaitable[Any]],
        learn: Callable[[str, str], str] = lambda _server, _registration: "",
        out: Callable[[str], str] = lambda _server: "",
    ) -> None:
        self._ask = ask
        #: Takes the registration of a connector; answers why it allows no use.
        self._learn = learn
        #: Why this process serves the connector to nobody. It is asked after the engine,
        #: whose newer record may have ended the reason.
        self._out = out
        self._read_again = read_again
        self._reading = asyncio.Lock()
        #: For each part the standing after which the catalog was last read again.
        self._read_for: dict[tuple[str, Part], Standing] = {}

    def _judged(self, server: str, now: Standing) -> Standing:
        """The answer with what the connector's registration says about its use."""
        if now.registration is None:
            return now
        return replace(now, barred=self._learn(server, now.registration))

    async def _asked(self, server: str, part: Part) -> Standing:
        try:
            async with asyncio.timeout(ASK_TIMEOUT_S):
                return self._judged(server, await self._ask(server, part))
        except Exception:
            logger.warning("the engine did not say whether %s is held", server)
            logger.debug("the question about %s failed", server, exc_info=True)
        _refuse(server, "the engine cannot be asked whether it still holds it", 5)

    async def refusal_of(self, server: str) -> str:
        """Why nothing goes to this connector now; empty when it may (R101.41)."""
        from arbora.api.invoke.pipeline import OperationRefused

        try:
            now = await self._asked(server, ("mcp_server", server))
        except OperationRefused as unknown:
            return str(unknown.details["reason"])
        return now.refusal() or self._out(server)

    async def current(
        self,
        server: str,
        part: Part,
        find: Callable[[], Awaitable[Any]],
        *,
        shared: bool = True,
        admit: Callable[[Any], Awaitable[None]] = _anybody,
    ) -> Any:
        """The item that ``find`` gives, once it is what the engine holds now.

        ``admit`` raises for a caller who may not use the item. It runs before a refusal
        that gives a reason, so nobody learns from one what is hidden from them
        (ARBORA-FLEET-R101.43).

        ``shared`` takes the answer that this invocation has already; the last check
        before the dispatch asks again.
        """

        async def ask() -> Standing:
            return await self._asked(server, part)

        now = await (shared_fact(("standing", server, part), ask) if shared else ask())
        await self._require_in(server, now, find, admit)
        item = await find()
        if item is None or now.shows(item):
            return item
        item = await self._after_reading((server, part), now, find)
        if item is None or item.held is None or now.shows(item):
            # Without a pack in the catalog the use has the rules of a connector without one.
            return item
        await admit(item)
        _refuse(server, "the pack of the connector is changing now", 5)

    async def _require_in(
        self,
        server: str,
        now: Standing,
        find: Callable[[], Awaitable[Any]],
        admit: Callable[[Any], Awaitable[None]],
    ) -> None:
        """Refuse a connector that is out, with the reason for who may know it."""
        if reason := now.refusal() or self._out(server):
            await admit(await find())
            _refuse(server, reason)

    async def _after_reading(
        self,
        name: tuple[str, Part],
        now: Standing,
        find: Callable[[], Awaitable[Any]],
    ) -> Any:
        """The item of a new read; calls that wait for the same read share it."""
        async with self._reading:
            item = await find()
            if (
                item is None
                or now.shows(item)
                or (item.held is None and self._read_for.get(name) == now)
            ):
                return item
            await self._read_again()
            self._read_for[name] = now
            return await find()


class _Unasked(Standing):
    """No engine was asked, so no catalog is older than its answer."""

    def shows(self, _item: Any) -> bool:
        return True


def or_unasked(
    standing: EngineStanding | None, out: Callable[[str], str]
) -> EngineStanding:
    """``standing``, or for a host without the engine's catalog the process's memory."""
    if standing is not None:
        return standing

    async def nothing(_server: str, _part: Part) -> Standing:
        return _Unasked(None, None)

    async def kept() -> None:
        return None

    return EngineStanding(nothing, kept, out=out)
