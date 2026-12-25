"""The serving process starts its work on one engine-client loop at a time (ARBORA-HOST-R042)."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.epistemic import EpistemicClientPool
from arbora.mcp_server.host_start import (
    run_process_startup,
    start_background_services,
)
from arbora.observability.state import Errors
from tests.test_epistemic_adapter import Client, context


class _Transport(Client):
    async def close(self) -> None:
        self.closed = True


@pytest.mark.spec("ARBORA-HOST-R042")
def test_background_services_start_after_process_startup_and_share_the_client() -> None:
    async def connect(**kwargs: Any) -> _Transport:
        return _Transport(kwargs["graph_name"], kwargs["verified_context"])

    pool = EpistemicClientPool(connect)
    caller = context("graph:read")
    events: list[str] = []
    used = threading.Event()
    failures: list[BaseException] = []
    startup_loop: list[asyncio.AbstractEventLoop] = []

    async def process_startup() -> None:
        startup_loop.append(asyncio.get_running_loop())
        await pool.connected_client(caller, "graph")
        events.append("startup-used-client")

    class Service:
        async def run(self, should_stop: Any) -> None:
            events.append(
                "service-started-after-startup-ended"
                if not startup_loop[0].is_running()
                else "service-started-while-startup-ran"
            )
            try:
                await pool.connected_client(caller, "graph")
            except RuntimeError as error:  # the assertion below names it
                failures.append(error)
            used.set()
            while not should_stop():
                await asyncio.sleep(0.01)

    invocation = SimpleNamespace(
        process_startup=process_startup, background_services=[Service()]
    )
    run_process_startup(invocation)
    assert events == ["startup-used-client"]
    host = start_background_services(invocation, Errors())
    try:
        assert used.wait(10)
    finally:
        host.stop()
        asyncio.run(pool.close())
    assert not failures, failures
    assert events == ["startup-used-client", "service-started-after-startup-ended"]


@pytest.mark.spec("ARBORA-HOST-R042")
def test_a_host_with_no_background_service_returns_none() -> None:
    ran: list[str] = []

    async def process_startup() -> None:
        ran.append("startup")

    invocation = SimpleNamespace(
        process_startup=process_startup, background_services=[]
    )
    run_process_startup(invocation)
    assert start_background_services(invocation, Errors()) is None
    assert ran == ["startup"]
    run_process_startup(None)
    assert start_background_services(None, Errors()) is None
