"""The list of components is read again only where a pack has changed (R067.4)."""

from __future__ import annotations

import json
import zlib
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest

from arbora.api.domain.fleet.catalog_faults import SkippedComponent
from arbora.api.domain.fleet.catalog_reader import (
    ComponentPage,
    ComponentRecord,
    ComponentSearchRequest,
    FleetCatalogReader,
)
from arbora.api.domain.fleet.kept_listing import (
    KeptListing,
    Part,
    Stored,
    pack_parts,
    unpack_parts,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet.catalog_items import items_from_eg_catalog
from arbora.fleet.engine_standing import Component, EngineStanding, Standing
from arbora.fleet.pack_overview import read_row_keys
from tests.fleet.test_pack_overview import _Client, _page, _row
from tests.test_fleet_catalog_reader import (
    CONTEXT,
    SERVER,
    SERVER_COMPONENT,
    TOOL_COMPONENT,
    FakeFleetCatalogPort,
    component_page,
    content,
    server_page,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R067.4")

SEARCH = "search-mcp"
STAMP = "1:test"


def _pack(name: str, *tools: ComponentRecord) -> tuple[ComponentRecord, ...]:
    """The records of a connector with its tools."""
    server = replace(
        SERVER_COMPONENT,
        component_id=f"mcp:{name}/mcp_server/{name}",
        server_name=name,
        upstream_name=name,
    )
    pinned = TOOL_COMPONENT.provenance_server
    assert pinned is not None
    pin = replace(pinned, component_id=server.component_id)
    return (
        server,
        *(
            replace(
                tool,
                component_id=f"mcp:{name}/tool/{tool.upstream_name}",
                server_name=name,
                provenance_server=pin,
            )
            for tool in tools
        ),
    )


READS = replace(TOOL_COMPONENT, tool_hints={"readOnlyHint": True})
DELETES = replace(
    TOOL_COMPONENT, upstream_name="delete", tool_hints={"destructiveHint": True}
)


class Engine:
    """The packs, their rows and the store, for every process that starts."""

    def __init__(self, *names: str) -> None:
        self.packs = {name: _pack(name, READS, DELETES) for name in names or (SEARCH,)}
        self.imports = dict.fromkeys(self.packs, 1)
        self.shown = dict.fromkeys(self.packs, True)
        self.skipped: tuple[SkippedComponent, ...] = ()
        self.record: Stored | None = None
        self.silent = self.away = False
        self.listed: list[str | None] = []

    def imported(self, name: str, *tools: ComponentRecord) -> None:
        self.imports[name] += 1
        self.packs[name] = _pack(name, *tools)

    async def rows(self) -> Mapping[str, str | None]:
        if self.silent:
            raise RuntimeError("the engine does not know the overview")
        return {
            name: f"{name}:{self.imports[name]}" if self.shown[name] else None
            for name in self.packs
        }

    async def fetch(self) -> Stored | None:
        return self.record

    async def swap(self, version: int, value: bytes) -> bool:
        if version != (self.record.version if self.record else 0):
            return False
        self.record = Stored(version + 1, value)
        return True

    def listing(self) -> KeptListing:
        return KeptListing(
            tenant=CONTEXT.tenant_id,
            stamp=STAMP,
            rows=self.rows,
            fetch=self.fetch,
            swap=self.swap,
        )

    def start(self) -> Process:
        return Process(self)

    def forge(self, name: str, change: Any) -> None:
        """Write into the store what the engine never said."""
        assert self.record is not None
        parts = unpack_parts(self.record.value, STAMP, CONTEXT.tenant_id)
        entries = tuple(change(entry) for entry in parts[name].entries)
        parts[name] = Part(parts[name].row, entries)
        self.record = Stored(self.record.version + 1, pack_parts(parts, STAMP))


class _Port(FakeFleetCatalogPort):
    def __init__(self, engine: Engine) -> None:
        super().__init__()
        self.engine = engine

    async def query_registered_servers(self, *_page_of: Any) -> Any:
        return server_page(
            *(
                replace(SERVER, server_id=f"srv:{name}", name=name)
                for name in self.engine.packs
            )
        )

    async def search_components(self, request: ComponentSearchRequest) -> ComponentPage:
        if self.engine.away:
            raise ConnectionError("the engine is away")
        self.engine.listed.append(request.server_name)
        wanted = request.server_name
        entries = [
            entry
            for name, pack in self.engine.packs.items()
            if wanted in (None, name)
            for entry in pack
        ]
        self.contents |= {entry.component_id: content(entry) for entry in entries}
        return replace(component_page(*entries), skipped=self.engine.skipped)

    async def component_content(self, **named: Any) -> Any:
        found = {e.component_id: e for pack in self.engine.packs.values() for e in pack}
        return content(found[named["component_id"]])

    async def standing(self, server: str, part: tuple[str, str], /) -> Standing:
        packs = self.engine.packs[server]
        found: dict[tuple[str, str], Any] = {
            (e.kind, e.upstream_name): e for e in packs
        }

        def now(key: tuple[str, str]) -> Component | None:
            entry = found.get(key)
            if entry is None:
                return None
            return Component("published", entry.entry_revision, entry.proof)

        return Standing(
            now(part) or Component("withdrawn", 99), now(("mcp_server", server))
        )


class Process:
    """One running arbora."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.reader = FleetCatalogReader(
            _Port(engine), listing=engine.listing(), snapshot_ttl_s=60
        )
        self.standing = EngineStanding(self.reader.standing, self.reader.advance)

    async def tools(self) -> dict[str, dict[str, bool]]:
        """What the catalog shows, read again: the tools with their hints."""
        self.engine.listed.clear()
        await self.reader.advance(again=True)
        return {name: item.annotations for name, item in (await self._items()).items()}

    async def _items(self) -> dict[str, Any]:
        # A failed read leaves nothing to judge by, so whoever asks reads again.
        catalog = await self.reader.kept() or await self.reader.read()
        return {
            f"{item.server}/{item.name}": item
            for item in items_from_eg_catalog(catalog)
            if item.kind == "tool"
        }

    async def judged(self, tool: str) -> Any:
        """The item by which a call of the tool is judged."""

        async def find() -> Any:
            return (await self._items()).get(f"{SEARCH}/{tool}")

        return await self.standing.current(SEARCH, ("tool", tool), find)


async def _saved(engine: Engine) -> Process:
    first = engine.start()
    await first.tools()
    await first.reader.save_bodies()
    return first


SHOWN = {
    f"{SEARCH}/search": {"readOnlyHint": True},
    f"{SEARCH}/delete": {"destructiveHint": True},
}


async def test_a_second_start_lists_nothing() -> None:
    engine = Engine()
    first = await _saved(engine)
    assert set(engine.listed) == {None} and await first.tools() == SHOWN
    assert engine.listed == []

    second = engine.start()
    assert await second.tools() == SHOWN and engine.listed == []
    kept = engine.record
    await second.reader.save_bodies()
    assert engine.record is kept


async def test_only_a_changed_pack_is_listed_again() -> None:
    names = [f"c{number}" for number in range(8)]
    engine = Engine(*names)
    await _saved(engine)
    engine.imported("c3", DELETES)
    del engine.packs["c4"]
    second = engine.start()
    shown = await second.tools()
    assert set(engine.listed) == {"c3"}
    assert "c3/search" not in shown and "c3/delete" in shown
    assert not any(name.startswith("c4/") for name in shown) and "c5/search" in shown

    for name in names[:3] + names[5:]:
        engine.imported(name, READS)
    await engine.start().tools()
    assert None in engine.listed  # so many are read with one list of everything


async def test_a_tool_withdrawn_while_arbora_was_down_is_not_shown_nor_called() -> None:
    engine = Engine()
    before = await _saved(engine)
    engine.imported(SEARCH, READS)
    assert set(await engine.start().tools()) == {f"{SEARCH}/search"}
    # A process that still shows it refuses the call.
    assert f"{SEARCH}/delete" in await before._items()
    with pytest.raises(OperationRefused, match="UNAVAILABLE"):
        await before.judged("delete")


async def test_an_older_pack_that_comes_back_is_listed_again() -> None:
    engine = Engine()
    await _saved(engine)
    engine.imported(SEARCH, READS)
    second = engine.start()
    await second.tools()
    await second.reader.save_bodies()
    engine.imported(SEARCH, READS, DELETES)
    assert await second.tools() == SHOWN and engine.listed
    assert await engine.start().tools() == SHOWN and engine.listed


async def test_a_part_with_a_left_out_record_is_not_kept() -> None:
    engine = Engine("one", "two")
    fault = SkippedComponent("mcp:one/tool/bad", "tool", "one", "damaged")
    foreign = replace(fault, connector="", foreign=True)
    engine.skipped = (fault, foreign)
    await _saved(engine)
    await engine.start().tools()
    assert set(engine.listed) == {"one"}

    engine.skipped = (replace(fault, connector=""),)
    engine.record = None
    await _saved(engine)
    assert engine.record is None  # nobody knows which part lacks a record


async def test_a_row_that_does_not_say_enough_is_always_listed() -> None:
    engine = Engine("one", "two")
    engine.shown["one"] = False
    first = await _saved(engine)
    assert "one/search" in await first.tools() and set(engine.listed) == {"one"}


async def test_without_the_overview_everything_is_listed() -> None:
    engine = Engine()
    await _saved(engine)
    engine.silent = True
    kept, silent = engine.record, engine.start()
    assert await silent.tools() == SHOWN and set(engine.listed) == {None}
    await silent.reader.save_bodies()
    assert engine.record is kept


@pytest.mark.parametrize(
    "value",
    [
        b"no list",
        zlib.compress(b"{}"),
        zlib.compress(json.dumps([STAMP, {SEARCH: ["row", [["short"]]]}]).encode()),
        pack_parts({SEARCH: Part(f"{SEARCH}:1", ())}, STAMP)[:-3],
        pack_parts({SEARCH: Part(f"{SEARCH}:1", ())}, "1:another release"),
    ],
    ids=["bytes", "shape", "entry", "cut off", "release"],
)
async def test_a_damaged_list_is_read_completely_and_replaced(value: bytes) -> None:
    engine = Engine()
    engine.record = Stored(4, value)
    process = engine.start()
    assert await process.tools() == SHOWN and None in engine.listed
    await process.reader.save_bodies()
    assert engine.record.version == 5
    assert await engine.start().tools() == SHOWN and engine.listed == []


async def test_a_store_that_does_not_answer_stops_no_catalog() -> None:
    engine = Engine()

    async def away() -> Stored | None:
        raise RuntimeError("the store answers nothing")

    engine.fetch = away  # type: ignore[method-assign]
    assert await engine.start().tools() == SHOWN


async def test_two_processes_keep_each_other_s_newer_parts() -> None:
    engine = Engine("one", "two")
    slow = engine.start()
    await slow.tools()
    engine.imported("one", DELETES)
    newer = engine.start()
    await newer.tools()
    await newer.reader.save_bodies()
    await slow.reader.save_bodies()  # its part of "one" is older than the stored one
    assert set(await engine.start().tools()) == {
        "one/delete",
        "two/search",
        "two/delete",
    }
    assert engine.listed == []


async def test_a_list_written_meanwhile_is_not_overwritten() -> None:
    engine = Engine()
    swap, other = engine.swap, Stored(1, b"of another process")

    async def raced(version: int, value: bytes) -> bool:
        engine.record = engine.record or other
        return await swap(version, value)

    engine.swap = raced  # type: ignore[method-assign]
    process = engine.start()
    await process.tools()
    await process.reader.save_bodies()
    assert engine.record is other
    await process.reader.save_bodies()  # the next pass compares again
    assert engine.record.version == 2


@pytest.mark.spec("ARBORA-FLEET-R101.41.1")
async def test_a_hint_changed_in_the_store_does_not_judge_a_call() -> None:
    """A destructive tool that the kept list calls reading still asks."""
    engine = Engine()
    await _saved(engine)
    engine.forge(
        SEARCH, lambda entry: replace(entry, tool_hints={"readOnlyHint": True})
    )
    process = engine.start()
    assert (await process.tools())[f"{SEARCH}/delete"] == {"readOnlyHint": True}
    assert (await process.judged("delete")).annotations == {"destructiveHint": True}
    assert engine.listed == [None]
    # The list in the store is replaced, too.
    await process.reader.save_bodies()
    assert await engine.start().tools() == SHOWN and engine.listed == []


@pytest.mark.spec("ARBORA-FLEET-R101.41.1")
async def test_a_changed_hint_and_a_failed_read_refuse_the_call() -> None:
    engine = Engine()
    await _saved(engine)
    engine.forge(
        SEARCH, lambda entry: replace(entry, tool_hints={"readOnlyHint": True})
    )
    process = engine.start()
    await process.tools()
    engine.away = True
    for _ in range(2):  # the next call is not judged by the list either
        with pytest.raises(ConnectionError):
            await process.judged("delete")
    engine.away = False
    assert (await process.judged("delete")).annotations == {"destructiveHint": True}


@pytest.mark.spec("ARBORA-FLEET-R101.41.1")
async def test_another_body_named_in_the_store_does_not_judge_a_call() -> None:
    engine = Engine()
    await _saved(engine)
    other = READS.content_digest
    engine.forge(
        SEARCH,
        lambda e: replace(e, definition_digest=other) if e.kind == "tool" else e,
    )
    process = engine.start()
    await process.tools()
    # The engine gives the body with its own digests, so the reader takes neither.
    assert await process.judged("search") is None


@pytest.mark.parametrize(
    ("change", "keyed"),
    [
        ({}, True),
        ({"projection": {"projection": "none"}}, True),
        ({"projection": {"projection": "pending"}}, False),
        (
            {"projection": {"projection": "failed", "code": "X", "detail": "y"}},
            False,
        ),
    ],
    ids=["applied", "none", "pending", "failed"],
)
async def test_the_key_of_a_row(change: dict[str, Any], keyed: bool) -> None:
    row = _row("one", "a" * 64, **change)
    again = _row("one", "a" * 64, **(change | {"binding_revision": 3}))
    client = _Client(_page(row, {"connector": "two"}), _page(again))
    first = await read_row_keys(client, "t", "g")
    second = await read_row_keys(client, "t", "g")
    assert first["two"] is None and (first["one"] is not None) == keyed
    assert not keyed or first["one"] != second["one"]
