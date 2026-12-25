"""A server's limit counts its own time, not the time in which arbora is busy."""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from typing import Any

import pytest

from arbora.fleet import fleet_start
from arbora.fleet.answer_time import within_own_time
from tests.fleet._support import serving_start
from tests.fleet.test_configured_fleet import _answer, _Mux

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.30")


def _work() -> None:
    time.sleep(0.2)


async def _keep_busy() -> None:
    """Holds the loop up again and again, as a start with a whole fleet does."""
    while True:
        _work()
        await asyncio.sleep(0)


async def _asks_ten_times(server: tuple[str, int]) -> str:
    """Ten requests one after the other; each waits for the loop to look."""
    reader, writer = await asyncio.open_connection(*server)
    for _ in range(10):
        writer.write(b"?\n")
        await writer.drain()
        assert await reader.readline() == b"!\n"
    writer.close()
    return "answered"


async def test_a_busy_loop_does_not_make_a_healthy_server_silent() -> None:
    async def serve(reader: Any, writer: Any) -> None:
        with suppress(ConnectionError):
            while await reader.readline():
                writer.write(b"!\n")
                await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    busy = asyncio.create_task(_keep_busy())
    began = time.monotonic()
    try:
        address = server.sockets[0].getsockname()
        assert await within_own_time(_asks_ten_times(address), 1.5) == "answered"
        assert time.monotonic() - began > 1.5, "a plain limit would have ended it"
    finally:
        busy.cancel()
        server.close()


async def test_a_server_that_says_nothing_uses_up_its_limit_and_is_left() -> None:
    ended = asyncio.Event()

    async def silent() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()

    began = time.monotonic()
    with pytest.raises(TimeoutError):
        await within_own_time(silent(), 0.2)
    assert ended.is_set() and time.monotonic() - began >= 0.2

    async def refused() -> None:
        raise ConnectionRefusedError

    with pytest.raises(ConnectionRefusedError):
        await within_own_time(refused(), 5)


async def test_a_late_server_is_known_as_soon_as_it_is_proven(monkeypatch: Any) -> None:
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    healed, proven, told = asyncio.Event(), [], []

    async def late() -> None:
        if not healed.is_set():
            raise ConnectionRefusedError

    async def settle(name: str) -> bool:
        proven.append(name)
        return True

    start = fleet_start.FleetStart(
        _Mux(late=late, good=_answer), serving_start(), settle=settle
    )
    start.answers.late_answer = lambda: told.append(list(proven))
    async with asyncio.timeout(5):
        running = asyncio.create_task(start.run())
        assert await start.answers.first("good")
        assert not await start.answers.first("late")
        later = asyncio.create_task(start.answers.later("late"))
        healed.set()
        assert await later
        assert await start.answers.first("late"), "the next pass takes it at once"
        assert told == [["good", "late"]]
        await running


async def test_nobody_waits_for_a_server_after_the_end(monkeypatch: Any) -> None:
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)

    async def dead() -> None:
        raise ConnectionRefusedError

    start = fleet_start.FleetStart(_Mux(dead=dead), serving_start())
    running = asyncio.create_task(start.run())
    async with asyncio.timeout(5):
        assert not await start.answers.first("dead")
        start.stop()
        await running
        assert not await start.answers.later("dead")
