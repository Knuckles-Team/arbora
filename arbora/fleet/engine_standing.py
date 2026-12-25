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

from arbora.core.call_facts import shared_fact, waiting_for
from arbora.fleet.admission import Facts, Verdict, admission

__all__ = [
    "EngineStanding",
    "Held",
    "Part",
    "Standing",
    "component_of",
    "or_unasked",
]

#: What a call says when its time ran out while the catalog was being read.
CATALOG_READ = "the fleet catalog is being read"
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
    #: What the record says about a use (``ComponentRecord.proof``).
    proof: str = ""


@dataclass(frozen=True, slots=True)
class Standing:
    """What the engine holds of one part of a pack and of its connector now."""

    part: Component | None
    server: Component | None
    #: The text of the connector's registration; ``None`` when nothing was recorded.
    registration: str | None = field(default=None, compare=False)
    #: What that registration says about the use of the connector.
    recorded: Facts = Facts()

    def facts(self) -> Facts:
        """What the engine says against a use.

        A connector without any record never had a pack; its tools ask a person.
        """
        return self.recorded | Facts(
            pack_withdrawn=_gone(self.server),
            part_withdrawn=self.server is not None and _gone(self.part),
        )

    def shows(self, item: Any) -> bool:
        """Whether a catalog that read these revisions shows the item as it is now."""
        return self._has_revisions_of(item) and not self.contradicts(item)

    def _has_revisions_of(self, item: Any) -> bool:
        if self.server is None or (item.kind == "tool" and self.part is None):
            return item.held is None
        own = self.part.revision if self.part and item.kind == "tool" else 0
        return bool(item.held == (own, self.server.revision))

    def contradicts(self, item: Any) -> bool:
        """Whether the item says something else than the engine's record of the tool.

        One revision of a record never changes. So the catalog was not read from the
        engine, and nothing that it says about the tool counts (R101.41.1).
        """
        return (
            item.kind == "tool"
            and self.part is not None
            and item.held is not None
            and item.held[0] == self.part.revision
            and item.proof != self.part.proof
        )


def _gone(component: Component | None) -> bool:
    return component is not None and component.lifecycle != _PUBLISHED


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


def _refuse_use(server: str, found: Verdict) -> NoReturn:
    """Refuse a connector that is out; the answer names its state and the way out."""
    from arbora.api.invoke.pipeline import OperationRefused

    raise OperationRefused("UNAVAILABLE", {"server": server, **found.details()})


async def _anybody(_item: Any) -> None:
    """The caller has passed every check of rights already."""


class EngineStanding:
    """Asks the engine about what is used, and reads a changed catalog again."""

    def __init__(
        self,
        ask: Callable[[str, Part], Awaitable[Standing]],
        advance: Callable[..., Awaitable[bool]],
        learn: Callable[[str, str], Facts] = lambda _server, _registration: Facts(),
        known: Callable[[str], Facts] = lambda _server: Facts(),
    ) -> None:
        self._ask = ask
        #: Takes the registration of a connector; answers what it says about its use.
        self._learn = learn
        #: What this process knows about the connector. It is asked after the engine,
        #: whose newer record may have ended it.
        self._known = known
        #: Waits until one more read of the catalog is over; whether it began afterwards.
        #: With ``doubt`` that read takes nothing from the kept list.
        self._advance = advance
        #: For each part the standing after which the catalog was last read again.
        self._read_for: dict[tuple[str, Part], Standing] = {}

    def _judged(self, server: str, now: Standing) -> Standing:
        """The answer with what the connector's registration says about its use."""
        if now.registration is None:
            return now
        return replace(now, recorded=self._learn(server, now.registration))

    async def _asked(self, server: str, part: Part) -> Standing:
        try:
            async with asyncio.timeout(ASK_TIMEOUT_S):
                return self._judged(server, await self._ask(server, part))
        except Exception:
            logger.warning("the engine did not say whether %s is held", server)
            logger.debug("the question about %s failed", server, exc_info=True)
        _refuse(server, "the engine cannot be asked whether it still holds it", 5)

    def out(self, server: str) -> bool:
        """Whether this process serves the connector to nobody, as far as it knows."""
        return not admission(self._known(server)).admitted

    async def refusal_of(self, server: str) -> str:
        """Why nothing goes to this connector now; empty when it may (R101.41)."""
        from arbora.api.invoke.pipeline import OperationRefused

        try:
            now = await self._asked(server, ("mcp_server", server))
        except OperationRefused as unknown:
            return str(unknown.details["reason"])
        return self._verdict(server, now).why

    def _verdict(self, server: str, now: Standing) -> Verdict:
        return admission(now.facts() | self._known(server))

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
        found = self._verdict(server, now)
        if not found.admitted:
            await admit(await find())
            _refuse_use(server, found)

    async def _after_reading(
        self,
        name: tuple[str, Part],
        now: Standing,
        find: Callable[[], Awaitable[Any]],
    ) -> Any:
        """The item of a newer read; calls that wait share the read (R067.3).

        A read that runs already may be enough. When it began before the change that the
        engine tells of, one more read follows for everybody who waited.
        """
        item = await find()
        if not _outdated(item, now) or self._has_no_pack(name, now, item):
            return item
        with waiting_for(CATALOG_READ):
            item = await self._newer(now, find)
        self._read_for[name] = now
        return item

    async def _newer(self, now: Standing, find: Callable[[], Awaitable[Any]]) -> Any:
        began_after = await self._advance()
        item = await find()
        if _is_enough(item, now, began_after):
            return item
        await self._advance(again=True, doubt=now.contradicts(item))
        return await find()

    def _has_no_pack(self, name: tuple[str, Part], now: Standing, item: Any) -> bool:
        """Whether a read after this very answer found the connector without a pack."""
        return item.held is None and self._read_for.get(name) == now


def _is_enough(item: Any, now: Standing, began_after: bool) -> bool:
    """Whether no other read can say more: a contradiction needs one without the list."""
    return not _outdated(item, now) or (began_after and not now.contradicts(item))


def _outdated(item: Any, now: Standing) -> bool:
    return item is not None and not now.shows(item)


class _Unasked(Standing):
    """No engine was asked, so no catalog is older than its answer."""

    def shows(self, _item: Any) -> bool:
        return True


def or_unasked(
    standing: EngineStanding | None, known: Callable[[str], Facts]
) -> EngineStanding:
    """``standing``, or for a host without the engine's catalog the process's memory."""
    if standing is not None:
        return standing

    async def nothing(_server: str, _part: Part) -> Standing:
        return _Unasked(None, None)

    async def kept(**_again: Any) -> bool:
        return True

    return EngineStanding(nothing, kept, known=known)
