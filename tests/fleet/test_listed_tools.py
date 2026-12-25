"""Tools that a running release lists beside its finished pack (ARBORA-FLEET-R041.32)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP
from scion_sdk.artifacts import delivered_pack
from scion_sdk.artifacts.served_pack import build_served_pack
from scion_sdk.mcp.versioning import tool_version
from scion_sdk.ports.session import TransportEndpoint
from scion_sdk.transports.mcp import McpTransport

from arbora.fleet import listed_tools, settled_effects
from arbora.fleet.catalog_items import items_of_server
from arbora.fleet.catalog_sources import _drop_unserved
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.listed_tools import (
    ORIGIN,
    Completed,
    ListedTools,
    ListedToolsMoved,
    report_of,
)
from arbora.fleet.onboarding_service import _list_for_everybody
from arbora.fleet.pack_statement import pack_tools
from arbora.fleet.server_registry import ServerRegistration, install_registry_view
from arbora.fleet.tool_rows import listed_digest, tools_digest

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.32")

ONE, TWO = '{"version": "1.0.0"}', '{"version": "2.0.0"}'


class _Store:
    """The key-value part of an engine that two processes share."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.rows: dict[str, tuple[bytes, int]] = {}
        self.scans = self.writes = 0
        self.down = False
        #: Runs before the next write, as another process would.
        self.between: Any = None
        monkeypatch.setattr(
            listed_tools, "bind_session_graph", lambda _g: contextlib.nullcontext()
        )
        for name in ("kv_scan", "kv_cas", "kv_get"):
            monkeypatch.setattr(listed_tools, f"send_{name}", getattr(self, name))
            monkeypatch.setattr(listed_tools, f"decode_{name}", lambda seen: seen)

    async def kv_scan(self, _client: Any, op: dict[str, Any], _graph: str) -> Any:
        if self.down:
            raise ConnectionError("the engine is away")
        self.scans += 1
        await asyncio.sleep(0)
        keys = [k for k in sorted(self.rows) if k > op.get("cursor", "")][:1]
        more = keys and keys[0] != max(self.rows)
        return SimpleNamespace(
            entries=[self._row(key) for key in keys],
            next_cursor=keys[0] if more else None,
        )

    def _row(self, key: str) -> Any:
        value, version = self.rows[key]
        return SimpleNamespace(key=key, value=value, version=version)

    async def kv_get(self, _client: Any, op: dict[str, Any], _graph: str) -> Any:
        return self._row(op["key"]) if op["key"] in self.rows else None

    async def kv_cas(self, _client: Any, op: dict[str, Any], _graph: str) -> Any:
        if self.between is not None:
            between, self.between = self.between, None
            await between()
        version = self.rows.get(op["key"], (b"", 0))[1]
        if version != op["expected_version"]:
            return SimpleNamespace(swapped=False, version=version)
        self.writes += 1
        self.rows[op["key"]] = (op["new"], version + 1)
        return SimpleNamespace(swapped=True, version=version + 1)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    return _Store(monkeypatch)


class _Connector:
    """A real server whose applications can start and stop."""

    def __init__(self, *tools: str) -> None:
        self.server: FastMCP[Any] = FastMCP("demo", version="1.0.0")
        self.asked = 0
        for name in tools:
            self.opens(name)

    def opens(self, name: str, description: str = "", **more: Any) -> None:
        async def run() -> str:
            return name

        self.server.tool(
            name=name,
            description=description or f"Read {name}.",
            annotations=more.pop("annotations", {"readOnlyHint": True}),
            **more,
        )(tool_version("1.0.0")(run))

    def closes(self, name: str) -> None:
        self.server.local_provider.remove_tool(name)

    def _session(self) -> Any:
        return McpTransport().session(TransportEndpoint(in_process=self.server))

    async def pack(self) -> Any:
        async with self._session() as session:
            return await build_served_pack(session, connector="demo-mcp")

    async def tools(self) -> tuple[Any, ...]:
        self.asked += 1
        async with self._session() as session:
            return tuple(await session.list_tools())

    async def listed(self) -> str:
        async with self._session() as session:
            tools = await session.list_tools()
        return tools_digest(
            [{"name": t.name, "description": t.description} for t in tools]
        )


async def _complete(
    known: ListedTools, pack: Any, connector: _Connector, evidence: str = ONE
) -> Completed:
    known.read_again()  # as a new pass does
    return await known.complete(
        pack,
        evidence=evidence,
        listed=await connector.listed(),
        ask=connector.tools,
        connect=lambda: (object(), "g"),
    )


def _names(pack: Any) -> set[str]:
    return {tool["name"] for tool in pack_tools(pack)}


def _entry(pack: Any, name: str) -> tuple[Any, dict[str, Any]]:
    (entry,) = (e for e in pack.archive.entries if e.name == name)
    part = entry.body
    return entry, json.loads(pack.archive.data[part.offset :][: part.length])


async def test_a_late_tool_joins_the_pack_and_asks_whatever_it_claims(
    store: _Store,
) -> None:
    connector = _Connector("look")
    pack = await connector.pack()
    connector.opens("cut", output_schema={"type": "object"})
    done = await _complete(ListedTools(), pack, connector)
    assert _names(done.pack) == {"look", "cut"} and done.added == ("cut",)
    entry, body = _entry(done.pack, "cut")
    assert entry.annotations.destructive_hint is True
    assert entry.annotations.read_only_hint is False
    assert body["origin"] == ORIGIN and body["input_schema"]["type"] == "object"
    stated, own = _entry(done.pack, "look")
    before, same = _entry(pack, "look")
    assert "origin" not in own and own == same
    assert stated.annotations == before.annotations
    assert done.differences == () and report_of(done) == {"tools_added": ["cut"]}


async def test_the_next_start_writes_nothing_also_while_the_application_is_closed(
    store: _Store,
) -> None:
    connector = _Connector("look")
    pack = await connector.pack()
    connector.opens("cut")
    first = await _complete(ListedTools(), pack, connector)
    open_again = await _complete(ListedTools(), pack, connector)
    asked = connector.asked
    connector.closes("cut")
    closed = await _complete(ListedTools(), pack, connector)
    assert store.writes == 1 and connector.asked == asked == 1
    assert first.pack.archive == open_again.pack.archive == closed.pack.archive
    assert open_again.absent == () and closed.absent == ("cut",)
    assert report_of(closed)["tools_not_available_now"] == ["cut"]
    assert [d.differences for d in (first, open_again, closed)] == [(), (), ()]


async def test_a_server_that_says_nothing_keeps_its_additions(store: _Store) -> None:
    connector = _Connector("look")
    pack = await connector.pack()
    connector.opens("cut")
    await _complete(ListedTools(), pack, connector)
    silent = await ListedTools().complete(
        pack,
        evidence=ONE,
        listed=None,
        ask=connector.tools,
        connect=lambda: (object(), "g"),
    )
    assert silent.added == ("cut",) and silent.absent is None and connector.asked == 1


async def test_additions_end_with_the_release_that_listed_them(store: _Store) -> None:
    connector = _Connector("look")
    known, pack = ListedTools(), await connector.pack()
    connector.opens("cut")
    await _complete(known, pack, connector)
    connector.closes("cut")
    upgraded = await _complete(known, pack, connector, TWO)
    assert upgraded.added == () and upgraded.pack is pack
    connector.opens("cut", "Cut again.")
    back = await _complete(known, pack, connector, TWO)
    assert _entry(back.pack, "cut")[1]["description"] == "Cut again."
    stated = await connector.pack()
    now = await _complete(known, stated, connector, TWO)
    assert now.added == () and now.pack is stated, "the pack states it itself"


async def test_a_changed_tool_is_not_taken_over(store: _Store) -> None:
    connector = _Connector("look")
    known, pack = ListedTools(), await connector.pack()
    connector.opens("cut")
    first = await _complete(known, pack, connector)
    for name in ("look", "cut"):
        connector.closes(name)
        connector.opens(name, "Does something else.")
    later = await _complete(known, pack, connector)
    assert later.pack.archive == first.pack.archive and store.writes == 1


async def test_two_processes_keep_each_others_tools(store: _Store) -> None:
    connector = _Connector("look")
    pack = await connector.pack()
    here, there = ListedTools(), ListedTools()
    connector.opens("cut")
    await _complete(there, pack, _Connector("look"))

    async def other() -> None:
        second = _Connector("look")
        second.opens("paint")
        await there.complete(
            pack,
            evidence=ONE,
            listed="",
            ask=second.tools,
            connect=lambda: (object(), "g"),
        )

    store.between = other
    done = await _complete(here, pack, connector)
    assert (
        done.added
        == ("cut", "paint")
        == (await _complete(ListedTools(), pack, connector)).added
    )


async def test_a_record_that_always_moves_is_a_named_fault(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = _Connector("look")
    pack = await connector.pack()
    connector.opens("cut")

    async def moved(*_request: Any) -> Any:
        return SimpleNamespace(swapped=False, version=9)

    monkeypatch.setattr(listed_tools, "send_kv_cas", moved)
    with pytest.raises(ListedToolsMoved, match="LISTED_TOOLS_MOVED: demo-mcp"):
        await _complete(ListedTools(), pack, connector)


async def test_unread_records_stop_the_pass_and_a_damaged_one_is_listed_again(
    store: _Store, caplog: pytest.LogCaptureFixture
) -> None:
    connector = _Connector("look")
    known, pack = ListedTools(), await connector.pack()
    connector.opens("cut")
    store.down = True
    with pytest.raises(ConnectionError):
        await _complete(known, pack, connector)
    store.down = False
    store.rows["demo-mcp"] = (b"damaged", 4)
    done = await _complete(known, pack, connector)
    assert done.added == ("cut",) and store.rows["demo-mcp"][1] == 5
    assert "is not readable" in caplog.text


async def test_one_pass_reads_the_records_once_for_all_connectors(
    store: _Store,
) -> None:
    connector = _Connector("look")
    known, pack = ListedTools(), await connector.pack()
    store.rows = {name: (b"damaged", 1) for name in ("a", "b")}

    async def one() -> Completed:
        return await known.complete(
            pack,
            evidence=ONE,
            listed=None,
            ask=connector.tools,
            connect=lambda: (object(), "g"),
        )

    await asyncio.gather(*(one() for _ in range(4)))
    assert store.scans == 2, "one read of two pages"


async def test_over_the_bound_no_tool_is_added_and_the_refusal_is_named(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector = _Connector("look")
    known, pack = ListedTools(), await connector.pack()
    connector.opens("cut")
    first = await _complete(known, pack, connector)
    connector.opens("paint")
    connector.opens("draw")
    size = len(first.pack.archive.data)
    monkeypatch.setattr(delivered_pack, "MAX_DOCUMENT_BYTES", size)
    done = await _complete(known, pack, connector)
    assert _names(done.pack) == {"look", "cut"} and store.writes == 1
    said = report_of(done)
    assert "LISTED_TOOLS_TOO_LARGE: demo-mcp" in said["tools_not_added"]
    assert said["differs_from_pack"] == ["draw", "paint"]


async def test_a_server_without_a_proof_adds_nothing(store: _Store) -> None:
    connector = _Connector("look")
    pack = await connector.pack()
    connector.opens("cut")
    done = await _complete(ListedTools(), pack, connector, "")
    assert done.pack is pack and store.scans == store.writes == 0
    assert done.differences == ({"tool": "cut", "served": True},)


async def test_a_list_is_compared_once_and_an_old_one_is_asked_for_again(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector, known = _Connector("look"), ListedTools()
    pack = await connector.pack()
    first = await connector.listed()
    assert not known.compared("demo-mcp", first)
    await _complete(known, pack, connector)
    assert known.compared("demo-mcp", first)

    connector.opens("carve")
    later = await connector.listed()
    assert not known.compared("demo-mcp", later), "the next pass looks at it"
    await _complete(known, pack, connector)
    assert known.compared("demo-mcp", later)

    assert known.compared("demo-mcp", ""), "it was asked a moment ago"
    monkeypatch.setattr(listed_tools, "ASK_AGAIN_S", 0.0)
    assert not known.compared("demo-mcp", "")


def test_the_list_of_one_person_is_nobodys_list() -> None:
    kept = {"tools": [{"name": "look", "description": ""}], "error": None}
    asks_each = {"persons-mcp"}
    probe = SimpleNamespace(
        asks_as_the_person=asks_each.__contains__,
        kept_fresh={"persons-mcp": kept, "demo-mcp": kept}.get,
    )
    multiplexer = SimpleNamespace(probe=probe)
    assert _list_for_everybody(multiplexer, "persons-mcp") is None
    assert _list_for_everybody(multiplexer, "demo-mcp") == listed_digest(kept)
    assert _list_for_everybody(multiplexer, "old-mcp") == ""


@pytest.fixture
def view() -> Any:
    url = "http://one:8000/mcp"
    one = ServerRegistration(name="one", url=url, kind="connector")
    made = ConfiguredView({"one": one})
    install_registry_view(made)
    yield made
    install_registry_view(None)


def _item(origin: str = "") -> Any:
    """The catalog item of a tool as the engine holds it."""
    body = {"input_schema": {"type": "object"}} | ({"origin": origin} if origin else {})
    entry = SimpleNamespace(
        kind="tool",
        server_name="one",
        upstream_name="cut",
        summary="Cut.",
        entry_revision=1,
        tool_hints={"destructiveHint": True},
    )
    content = SimpleNamespace(body=json.dumps(body).encode())
    server = SimpleNamespace(
        component=SimpleNamespace(entry_revision=1, server_name="one"),
        provides=(SimpleNamespace(entry=entry, content=content),),
    )
    (item,) = items_of_server(server)
    return item


def test_a_reader_sees_the_origin_and_that_the_application_is_closed(
    view: ConfiguredView,
) -> None:
    assert _item().details in (None, {})
    item = _item(ORIGIN)
    settled_effects.note_absent("one", ("cut",))
    merged = {item.id: item}
    _drop_unserved(merged, "one", {"tools": [], "error": None}, set())
    assert merged == {}, "without the mark a tool that is not served goes"
    merged = {item.id: item}
    kept = settled_effects.absent_items("one")
    _drop_unserved(merged, "one", {"tools": [], "error": None}, kept)
    settled_effects.mark_absent(merged)
    shown = merged[item.id].public()
    assert shown["origin"] == ORIGIN and shown["availability"] == "not_available_now"
    mark = view.proof_mark
    settled_effects.note_absent("one", ("cut",))
    assert view.proof_mark is mark, "an unchanged state makes no new catalog"
    settled_effects.note_absent("one", ())
    assert view.proof_mark is not mark and not settled_effects.absent_items("one")
