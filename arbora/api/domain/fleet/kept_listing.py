"""The engine's list of components, kept by connector (ARBORA-FLEET-R067.4).

One answer of the engine tells for every connector which pack it holds. A part of the list
whose connector still has the same row is taken as it was read; only the other parts are
listed again. Each import raises a number in that row, so an older pack that comes back is
another row. A row that does not say whether its components are visible has no key, and its
part is always listed.

The kept list is for showing and finding. A use compares it with the engine's own record
(ARBORA-FLEET-R101.41), and :attr:`KeptListing.doubted` drops it when both do not agree.
"""

from __future__ import annotations

import json
import logging
import zlib
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from typing import Any, Final, NamedTuple

from arbora.api.domain.fleet.catalog_reader import (
    ComponentLifecycle,
    ComponentPage,
    ComponentPin,
    ComponentRecord,
)

__all__ = ["KeptListing", "Part", "Stored", "pack_parts", "unpack_parts"]

logger = logging.getLogger(__name__)

#: The search of one connector walks the whole list in the engine, so more changed
#: connectors than this are read with one list of everything.
MAX_SINGLE: Final = 5
#: What one record may hold unpacked; a larger one is not read.
MAX_UNPACKED: Final = 256 * 1024 * 1024


class Part(NamedTuple):
    """The components of one connector, and the key of the row that they were read under."""

    row: str
    entries: tuple[ComponentRecord, ...]


class Stored(NamedTuple):
    """The record of the store with the version that a replacement has to name."""

    version: int
    value: bytes


#: Every connector with the key of its row; ``None`` when the row has no key.
type Rows = Mapping[str, str | None]
type Pages = AsyncIterator[ComponentPage]
type Parts = dict[str, Part]


def _written(entry: ComponentRecord) -> list[Any]:
    pin = entry.provenance_server
    return [
        entry.component_id,
        entry.kind,
        entry.upstream_name,
        entry.summary,
        entry.entry_revision,
        entry.definition_digest,
        entry.content_digest,
        pin and [pin.component_id, pin.definition_digest],
        entry.tool_hints and dict(entry.tool_hints),
        entry.media_type,
    ]


def _read(tenant: str, server: str, row: list[Any]) -> ComponentRecord:
    component, kind, name, summary, revision, definition, content, pin, hints, media = (
        row
    )
    return ComponentRecord(
        component_id=component,
        kind=kind,
        server_name=server,
        upstream_name=name,
        summary=summary,
        tenant_id=tenant,
        entry_revision=revision,
        definition_digest=definition,
        content_digest=content,
        lifecycle=ComponentLifecycle.PUBLISHED,
        provenance_server=pin and ComponentPin(pin[0], "mcp_server", pin[1]),
        tool_hints=hints,
        media_type=media,
    )


def pack_parts(parts: Parts, stamp: str) -> bytes:
    """The parts as one value of the store."""
    rows = {
        name: [part.row, [_written(entry) for entry in part.entries]]
        for name, part in sorted(parts.items())
    }
    return zlib.compress(json.dumps([stamp, rows]).encode(), 6)


def unpack_parts(value: bytes, stamp: str, tenant: str) -> Parts:
    """The parts of a value; none when another release wrote it.

    Raises:
        ValueError: the value is damaged.
    """
    unpacker = zlib.decompressobj()
    try:
        text = unpacker.decompress(value, MAX_UNPACKED)
        if not unpacker.eof:
            raise ValueError("the list is cut off or too large")
        written, rows = json.loads(text)
        if written != stamp:
            return {}
        return {
            name: Part(row, tuple(_read(tenant, name, entry) for entry in entries))
            for name, (row, entries) in rows.items()
        }
    except (zlib.error, TypeError, AttributeError, IndexError, KeyError) as damaged:
        raise ValueError("the list cannot be read") from damaged


class KeptListing:
    """The parts of this process, filled from the store and written back to it."""

    def __init__(
        self,
        *,
        tenant: str,
        stamp: str,
        rows: Callable[[], Awaitable[Rows]],
        fetch: Callable[[], Awaitable[Stored | None]],
        swap: Callable[[int, bytes], Awaitable[bool]],
    ) -> None:
        self._tenant, self._stamp = tenant, stamp
        self._rows, self._fetch, self._swap = rows, fetch, swap
        self._parts: Parts = {}
        self._loaded = False
        #: Whether the engine's own record of a tool said something else. Then everything
        #: is listed again, and what the store holds is replaced.
        self.doubted = False
        #: The keys of the parts that the store held when it was last seen.
        self._stored: dict[str, str] = {}
        #: Whether what the store holds must be replaced, whatever its keys say.
        self._distrusted = False

    async def entries(
        self, read: Callable[[str | None], Pages]
    ) -> AsyncIterator[ComponentPage | tuple[ComponentRecord, ...]]:
        """The kept entries, then the pages of what has to be listed again.

        ``read`` lists one connector, or everything. The rows are asked for first: what
        changes afterwards is kept under a key that no later row has.
        """
        doubted, rows = self.doubted, await self._now()
        kept = await self._unchanged(rows)
        asked: list[str | None] = [name for name in rows if name not in kept]
        if not kept or len(asked) > MAX_SINGLE:
            kept, asked = {}, [None]
        for part in kept.values():
            yield part.entries
        fresh = _Collected()
        async for page in _pages_of(asked, read):
            fresh.add(page)
            yield page
        self._take(kept, fresh.parts(rows, kept), rows)
        self.doubted = self.doubted and not doubted

    def _take(self, kept: Parts, fresh: Parts, rows: Rows) -> None:
        """What was read is the kept list now; without rows nothing can be kept anew."""
        if rows:
            self._parts = kept | fresh

    async def save(self) -> None:
        """Write the parts that the engine still confirms, beside those of other processes."""
        mine = self._parts
        if _keys(mine) == self._stored and not self._distrusted:
            return
        rows = await self._now()
        stored = await self._fetch()
        theirs = {} if self._distrusted else self._unpacked(stored)
        best = _confirmed(theirs, rows) | _confirmed(mine, rows)
        # Another process may write meanwhile; then the next pass compares again.
        if best and await self._holds(best, theirs, stored):
            self._stored, self._distrusted = _keys(mine), False

    async def _holds(self, best: Parts, theirs: Parts, stored: Stored | None) -> bool:
        """Whether the store holds ``best``, after a write if it needs one."""
        if _keys(best) == _keys(theirs):
            return True
        value = pack_parts(best, self._stamp)
        return await self._swap(stored.version if stored else 0, value)

    async def _now(self) -> Rows:
        """The rows of the engine; none when it does not tell them."""
        try:
            return await self._rows()
        except (RuntimeError, ValueError, OSError) as exc:
            logger.warning("the engine tells no rows of the packs: %s", exc)
            return {}

    async def _unchanged(self, rows: Rows) -> Parts:
        if self.doubted:
            self._loaded = self._distrusted = True
            return {}
        if rows and not self._loaded:
            self._loaded = True
            self._parts = self._unpacked(await self._stored_value())
            self._stored = _keys(self._parts)
        return _confirmed(self._parts, rows)

    async def _stored_value(self) -> Stored | None:
        try:
            return await self._fetch()
        except (RuntimeError, ValueError, OSError) as exc:
            logger.warning("the stored list is not readable: %s", exc)
            return None

    def _unpacked(self, stored: Stored | None) -> Parts:
        if stored is None:
            return {}
        try:
            return unpack_parts(stored.value, self._stamp, self._tenant)
        except ValueError as damaged:
            logger.warning("the stored list is not used: %s", damaged)
            return {}


def _confirmed(parts: Parts, rows: Rows) -> Parts:
    """The parts whose connector still has the row that they were read under."""
    return {name: part for name, part in parts.items() if rows.get(name) == part.row}


def _keys(parts: Parts) -> dict[str, str]:
    return {name: part.row for name, part in parts.items()}


async def _pages_of(
    names: Iterable[str | None], read: Callable[[str | None], Pages]
) -> Pages:
    for name in names:
        async for page in read(name):
            yield page


class _Collected:
    """What was listed again, by connector."""

    def __init__(self) -> None:
        self._entries: dict[str, list[ComponentRecord]] = defaultdict(list)
        #: The connectors with a record that was left out; "" when nobody knows whose.
        self._incomplete: set[str] = set()

    def add(self, page: ComponentPage) -> None:
        for entry in page.entries:
            self._entries[entry.server_name].append(entry)
        self._incomplete |= {
            # A foreign record claims no connector, so no part lacks it.
            fault.connector
            for fault in page.skipped
            if not fault.foreign
        }

    def parts(self, rows: Rows, kept: Iterable[str]) -> Parts:
        """The complete parts whose row has a key."""
        if "" in self._incomplete:
            return {}
        left_out = self._incomplete.union(kept)
        return {
            name: Part(row, tuple(self._entries[name]))
            for name, row in rows.items()
            if row is not None and name not in left_out
        }
