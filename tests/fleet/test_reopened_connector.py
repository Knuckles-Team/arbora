"""A connector that is tried again serves calls on the loop that serves (R101.49).

The start of the fleet has a thread and a loop of its own. A connection that begins there
looks open and never answers a call of the serving loop.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
from arbora.core.settings import RuntimeConfig
from arbora.fleet import fleet_start, reachable_address, shared_multiplexer
from arbora.fleet.child_machines import ChildState
from arbora.fleet.child_resilience import ChildRuntime
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.reachable_address import AddressRefused, server_refusal
from arbora.fleet.release_proof import known_facts
from arbora.fleet.server_admin import ServerAdmin
from arbora.fleet.server_registry import ServerRegistration, install_registry_view
from tests.fleet._support import serving_start
from tests.fleet.external_support import mcp_app, serve, tool_server
from tests.fleet.test_connection_of_nobody import _session

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-FLEET-R101.49")]


@pytest.fixture(scope="module")
def url() -> Iterator[str]:
    with serve(mcp_app(tool_server())) as base:
        yield f"{base}/mcp"


class _Fleet:
    """One mounted connector, whose name can lead inside, and the loop that serves it."""

    def __init__(self, url: str) -> None:
        self.inside, self.connected_on = False, list[str]()
        self.child = ChildRuntime(
            "notes",
            connect=self._connect,
            confirmations=PlanConfirmations(),
            config=RuntimeConfig(),
        )
        self.child.restart_backoff_base = 0.01
        self.url = url
        self.asked = 0
        self.mux = SimpleNamespace(
            children={"notes": self.child},
            fleet=SimpleNamespace(config=None),
            load_catalog=lambda: {"notes": {}},
            probe_server=self._probe,
            _probe_cache={},
        )
        self.view = ConfiguredView({})
        self.view.private_hosts = ()
        self.view.put(
            ServerRegistration(
                name="notes",
                kind="connector",
                transport="streamable-http",
                url="https://notes.example/mcp",
            )
        )
        registry: Any = SimpleNamespace()
        self.admin = ServerAdmin(registry, self.mux, _session("process"))
        self.view.try_again = self.admin.try_again

    async def _connect(self, stack: Any) -> tuple[list[Any], list[Any]]:
        if self.inside:
            raise AddressRefused
        self.connected_on.append(threading.current_thread().name)
        client = await stack.enter_async_context(Client(self.url))
        return [client.session], []

    async def _probe(self, _name: str, timeout: float) -> dict[str, Any]:
        self.asked += 1
        return {"error": "", "tools": []}

    def fault(self, _url: str, _hosts: Any) -> str:
        return {True: "ADDRESS_NOT_ALLOWED", False: ""}[self.inside]

    async def fails(self) -> None:
        self.inside = True
        self.child.request_restart(reason="test")
        await _until(lambda: self.child.state is ChildState.FAILED)

    async def says(self) -> str:
        async with asyncio.timeout(10):
            answer = await self.child.call_tool("echo", {"text": "hi"})
        return str(answer.content[0].text)


async def _until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while not true():
            await asyncio.sleep(0.01)


@pytest.fixture
def bound() -> bool:
    return True


@pytest.fixture
async def fleet(
    url: str, bound: bool, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Fleet]:
    fleet = _Fleet(url)
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    monkeypatch.setattr(fleet_start, "KEY_PAUSE_S", 0.05)
    monkeypatch.setattr(reachable_address, "resolved_fault", fleet.fault)
    shared_multiplexer._reset_served_multiplexer_for_tests()
    mux: Any = fleet.mux
    shared_multiplexer.bind_served_multiplexer(mux)
    if bound:
        shared_multiplexer.claim_served_multiplexer_loop(mux)
    install_registry_view(fleet.view)
    await fleet.child.start()
    yield fleet
    await fleet.child.aclose()
    install_registry_view(None)
    shared_multiplexer._reset_served_multiplexer_for_tests()


def _in_its_thread(work: Callable[[], Coroutine[Any, Any, Any]]) -> threading.Thread:
    thread = threading.Thread(
        target=lambda: asyncio.run(work()), name="fleet-start", daemon=True
    )
    thread.start()
    return thread


async def test_a_call_is_answered_after_the_name_led_inside_for_a_while(
    fleet: _Fleet,
) -> None:
    start = fleet_start.FleetStart(fleet.mux, serving_start(), remember=lambda: None)
    assert await fleet.says() == "echo:hi"
    thread = _in_its_thread(start.run)
    try:
        await _until(lambda: fleet.asked > 0)
        for _ in range(2):
            await fleet.fails()
            assert known_facts("notes").address
            fleet.inside = False
            await _until(lambda: fleet.child.state is ChildState.UP)
            assert await fleet.says() == "echo:hi"
            await _until(lambda: not known_facts("notes").address)
    finally:
        start.stop()
        await asyncio.to_thread(thread.join, 10)
    assert await fleet.says() == "echo:hi"  # the loop of the start has ended
    assert set(fleet.connected_on) == {threading.current_thread().name}


async def test_a_call_is_answered_after_the_listener_key_was_replaced(
    fleet: _Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet.fails()
    fleet.inside = False
    monkeypatch.setattr(fleet_start, "take_replaced_key", lambda _name, _config: True)
    start = fleet_start.FleetStart(fleet.mux, serving_start())
    thread = _in_its_thread(lambda: start._new_key_for("notes"))
    await asyncio.to_thread(thread.join, 10)
    await _until(lambda: fleet.child.state is ChildState.UP)
    assert await fleet.says() == "echo:hi"


@pytest.mark.parametrize("bound", [False])
async def test_before_arbora_serves_the_step_runs_where_it_was_asked_for(
    fleet: _Fleet,
) -> None:
    await fleet.fails()
    fleet.inside = False
    await fleet.admin.try_again("notes")
    await _until(lambda: fleet.child.state is ChildState.UP)
    assert await fleet.says() == "echo:hi"


async def test_who_asks_about_the_server_does_not_take_its_next_try_away(
    fleet: _Fleet,
) -> None:
    await fleet.fails()
    fleet.inside = False
    assert await server_refusal("notes") == ""
    assert list(fleet.view.leads_inside) == ["notes"]
    start = fleet_start.FleetStart(fleet.mux, serving_start())
    assert await start._opened(fleet.view) == ["notes"]
    assert list(fleet.view.leads_inside) == ["notes"]  # it is not up yet
    await start._comes_back("notes")
    assert fleet.child.state is ChildState.UP and not fleet.view.leads_inside


async def test_a_server_that_does_not_come_up_keeps_its_entry(
    fleet: _Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet.fails()
    monkeypatch.setattr(reachable_address, "resolved_fault", lambda _url, _hosts: "")
    start = fleet_start.FleetStart(fleet.mux, serving_start())
    for _ in range(2):
        assert await start._opened(fleet.view) == ["notes"]
        await start._comes_back("notes")
        assert list(fleet.view.leads_inside) == ["notes"]
