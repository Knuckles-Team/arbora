"""Calls that need a newer catalog share the read that already runs."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.catalog_reader import FleetCatalogReader
from arbora.api.errors import to_envelope
from arbora.api.invoke.pipeline import _effective_op
from arbora.core.call_facts import call_facts
from arbora.fleet.engine_standing import Component, EngineStanding, Standing
from tests.test_fleet_catalog_reader import (
    SERVER,
    SERVER_COMPONENT,
    TOOL_COMPONENT,
    GatedPort,
    component_page,
    content,
    server_page,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R067.3")
SERVER_NOW = SERVER_COMPONENT.entry_revision


def _held(tool_revision: int) -> tuple[int, int]:
    return tool_revision, SERVER_NOW


class Start:
    """A process that has begun its first read of the catalog and already serves."""

    def __init__(self) -> None:
        self.port = GatedPort(
            server_pages=[server_page(SERVER) for _ in range(20)],
            component_pages=[component_page(SERVER_COMPONENT, TOOL_COMPONENT)],
        )
        self.reader = FleetCatalogReader(self.port, snapshot_ttl_s=60.0)
        self.standing = EngineStanding(self._now, self.reader.advance)
        self.engine_holds = TOOL_COMPONENT.entry_revision
        self.read_once = False
        self.own = asyncio.create_task(self._read())

    @property
    def reads(self) -> int:
        """How many whole reads of the catalog have reached the engine."""
        return len(self.port.server_calls)

    async def _now(self, _server: str, _part: Any) -> Standing:
        tool = Component("published", self.engine_holds)
        return Standing(tool, Component("published", SERVER_NOW))

    async def _read(self) -> None:
        await self.reader.read(fresh=True)
        self.read_once = True

    async def _find(self) -> Any:
        """Until the first read ends nobody waits for it: the tool has no pack yet."""
        if not self.read_once:
            return SimpleNamespace(kind="tool", held=None, proof="")
        (tool,) = (await self.reader.read()).servers[0].provides
        return SimpleNamespace(
            kind="tool", proof="", held=_held(tool.entry.entry_revision)
        )

    async def call(self) -> Any:
        return await self.standing.current("one", ("tool", "x"), self._find)

    def import_pack(self) -> None:
        moved = replace(TOOL_COMPONENT, entry_revision=9)
        self.engine_holds = 9
        self.port.listings = max(
            self.port.listings, 1
        )  # each listing is new from now on
        self.port.current[moved.component_id] = moved
        self.port.contents[moved.component_id] = content(moved)


async def _three_calls(start: Start) -> list[asyncio.Task[Any]]:
    calls = [asyncio.create_task(start.call()) for _ in range(3)]
    await asyncio.sleep(0.01)
    return calls


async def test_calls_during_the_first_read_take_that_read() -> None:
    start = Start()
    calls = await _three_calls(start)
    start.port.gate.set()
    found = await asyncio.gather(*calls)
    await start.own
    assert {item.held for item in found} == {_held(7)}
    assert start.reads == 1


async def test_a_call_that_is_tried_again_does_not_begin_at_zero() -> None:
    """Each try ends at its limit; the read goes on and serves the next one."""
    start = Start()
    await asyncio.sleep(0.01)
    for _ in range(3):
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(start.call(), timeout=0.01)
    start.port.gate.set()
    assert (await start.call()).held == _held(7)
    await start.own
    assert start.reads == 1


async def test_a_read_that_does_not_show_the_change_is_followed_by_one_more() -> None:
    """The new read begins after the running one, once for everybody who waits."""
    start = Start()
    calls = await _three_calls(start)
    start.port.gate.set()
    while not start.port.search_calls:
        await asyncio.sleep(0)
    start.import_pack()
    late = await _three_calls(start)
    found = await asyncio.gather(*late)
    await asyncio.gather(start.own, *calls, return_exceptions=True)
    assert {item.held for item in found} == {_held(9)}
    assert start.reads == 2


async def test_what_was_taken_away_is_not_served_from_the_read_that_runs() -> None:
    """Its result is neither served nor kept, and who waits takes the next read."""
    start = Start()
    calls = await _three_calls(start)
    plain = asyncio.create_task(start.reader.read())
    await asyncio.sleep(0.01)
    start.reader.forget()
    start.port.gate.set()
    found = await asyncio.gather(*calls)
    catalog = await plain
    await start.own
    assert {item.held for item in found} == {_held(7)}
    assert await start.reader.read() is catalog
    assert start.reads == 1  # the forgotten read ended before it reached the engine


async def test_a_failed_read_is_one_failure_for_all_who_wait() -> None:
    """Who waited for the failed read joins one new try; nobody begins their own."""
    start = Start()
    calls = await _three_calls(start)
    tries = 0

    async def refuse(request: Any) -> Any:
        nonlocal tries
        tries += 1
        await asyncio.sleep(0)
        raise ConnectionError("engine")

    start.port.search_components = refuse  # type: ignore[method-assign]
    start.port.gate.set()
    failed = await asyncio.gather(start.own, *calls, return_exceptions=True)
    assert [type(fault) for fault in failed] == [ConnectionError] * 4
    assert tries == 2


def test_a_call_takes_the_read_that_runs_on_another_thread() -> None:
    """arbora reads its first catalog beside the loop that answers calls (R078)."""
    port = GatedPort()
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)
    began, go_on = threading.Event(), threading.Event()
    listed = port.query_registered_servers

    async def slow(*args: Any) -> Any:
        began.set()
        await asyncio.to_thread(go_on.wait, 10)
        port.gate.set()
        return await listed(*args)

    port.query_registered_servers = slow  # type: ignore[method-assign]

    async def call() -> Any:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.advance(), 0.01)
        go_on.set()
        assert await reader.advance() is False
        return await reader.read()

    with ThreadPoolExecutor(1) as beside:
        own = beside.submit(asyncio.run, reader.read(fresh=True))
        assert began.wait(10)
        found = asyncio.run(call())
        assert found is own.result(10)
    assert len(port.server_calls) == 1


def test_a_read_whose_thread_ends_leaves_nobody_waiting() -> None:
    port = GatedPort()
    reader = FleetCatalogReader(port, snapshot_ttl_s=60.0)

    async def leave() -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(reader.read(), 0.01)

    async def begin_only() -> None:
        copy = await reader._fleet_copy()
        copy._joined(after_change=False)  # the loop ends before its first step

    async def later() -> Any:
        port.gate = asyncio.Event()
        port.gate.set()
        return await asyncio.wait_for(reader.read(), 10)

    asyncio.run(leave())
    asyncio.run(begin_only())
    assert asyncio.run(later()).servers


async def test_a_call_whose_time_runs_out_says_what_it_waited_for() -> None:
    start = Start()

    async def effect(*_args: Any) -> Any:
        return await start.call()

    services: Any = SimpleNamespace(
        fleet_effect=effect, config=SimpleNamespace(mcp_dynamic_discovery_timeout=0.02)
    )
    op: Any = SimpleNamespace(id="fleet.call")
    with call_facts():
        refused: Any = await _effective_op(op, {}, None, services)  # type: ignore[arg-type]
    assert refused.code == "UNAVAILABLE"
    _status, envelope = to_envelope(
        refused, op="fleet.call", request_id="r", registry_digest="d"
    )
    assert envelope["error"]["details"] == {
        "reason": "the_fleet_catalog_is_being_read",
        "retry_after_s": 5,
    }
    start.port.gate.set()
    await start.own
