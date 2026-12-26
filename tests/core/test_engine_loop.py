"""The one loop in which waiting code asks the engine (ARBORA-HOST-R053.6)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from typing import Any

import pytest

from arbora import epistemic
from arbora.core import engine_loop as module
from arbora.core.engine_loop import (
    EDGES,
    EngineAnswerLost,
    EngineLoop,
    EngineLoopRefused,
    EngineLoopSlot,
    LoopEvent,
    LoopState,
    LoopTransitionRefused,
    transition,
)
from arbora.epistemic import EpistemicClientPool, lasting_engine_loop, run_blocking
from tests.test_epistemic_adapter import Client, context

pytestmark = pytest.mark.spec("ARBORA-HOST-R053.6")


@pytest.mark.parametrize("state", LoopState)
@pytest.mark.parametrize("event", LoopEvent)
def test_every_edge_of_the_loop(state: LoopState, event: LoopEvent) -> None:
    follows = EDGES.get((state, event))
    if follows is None:
        with pytest.raises(LoopTransitionRefused, match="TRANSITION_ILLEGAL"):
            transition(state, event)
    else:
        assert transition(state, event) is follows


@pytest.fixture
def lasting(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[int], EngineLoop]]:
    """Starts the loop of this process, as a host does."""
    slot = EngineLoopSlot()
    monkeypatch.setattr(epistemic, "ENGINE_LOOP", slot)

    def start(at_once: int = 4) -> EngineLoop:
        loop = lasting_engine_loop(at_once)
        slot.open(loop)
        return loop

    yield start
    slot.close()


class Connected:
    """The clients of a pool, with the loop that connected each of them."""

    def __init__(self) -> None:
        self.clients: list[Client] = []
        self.loops: set[asyncio.AbstractEventLoop] = set()
        self.pool = EpistemicClientPool(self._connect)

    async def _connect(self, **given: Any) -> Client:
        self.loops.add(asyncio.get_running_loop())
        client = Client(given["graph_name"], given["verified_context"])
        self.clients.append(client)
        return client

    def ask(self, graph: str = "graph", during: Any = None) -> Client:
        async def request() -> Client:
            client = await self.pool.connected_client(context("graph:read"), graph)
            if during is not None:
                await during()
            return client  # type: ignore[return-value]

        return run_blocking(request)


def test_requests_one_after_another_share_one_connection(
    lasting: Callable[..., EngineLoop],
) -> None:
    loop, engine = lasting(), Connected()
    with ThreadPoolExecutor(3) as threads:
        answers = [threads.submit(engine.ask).result() for _ in range(20)]
    assert set(map(id, answers)) == {id(engine.clients[0])}
    assert len(engine.clients) == len(engine.loops) == 1
    loop.close()
    assert engine.clients[0].closed and loop.state is LoopState.CLOSED


async def test_code_with_a_loop_of_its_own_uses_the_same_one(
    lasting: Callable[..., EngineLoop],
) -> None:
    lasting()
    engine = Connected()
    own = await engine.pool.connected_client(context("graph:read"), "graph")
    assert engine.ask() is engine.ask() is not own
    assert await engine.pool.connected_client(context("graph:read"), "graph") is own
    assert len(engine.clients) == 2


def test_a_hanging_request_holds_up_nobody_and_shares_nothing(
    lasting: Callable[..., EngineLoop],
) -> None:
    lasting(3)
    engine, release, begun = Connected(), threading.Event(), threading.Event()

    async def hang() -> None:
        begun.set()
        while not release.is_set():
            await asyncio.sleep(0.005)

    with ThreadPoolExecutor(1) as threads:
        slow = threads.submit(engine.ask, during=hang)
        assert begun.wait(5)
        assert {id(engine.ask()) for _ in range(5)} == {id(engine.clients[1])}
        assert not slow.done()
        release.set()
        assert slow.result(5) is engine.clients[0]
    assert len(engine.clients) == 2


def test_the_operator_bounds_how_many_are_at_work(
    lasting: Callable[..., EngineLoop],
) -> None:
    lasting(2)
    engine, now, most = Connected(), [0], [0]

    async def count() -> None:
        now[0] += 1
        most[0] = max(most[0], now[0])
        await asyncio.sleep(0.01)
        now[0] -= 1

    with ThreadPoolExecutor(8) as threads:
        list(threads.map(lambda _n: engine.ask(during=count), range(16)))
    assert most == [2] and len(engine.clients) == 2


def test_the_connection_that_waited_longest_is_closed_first(
    lasting: Callable[..., EngineLoop],
) -> None:
    lasting(2)
    engine = Connected()
    for graph in ("a", "b", "a", "c"):
        engine.ask(graph)
    closed = {client.graph: client.closed for client in engine.clients}
    assert closed == {"a": False, "b": True, "c": False}


def test_a_failed_request_gives_its_connection_back(
    lasting: Callable[..., EngineLoop],
) -> None:
    lasting()
    engine = Connected()

    async def fail() -> None:
        raise ValueError("refused")

    with pytest.raises(ValueError, match="refused"):
        engine.ask(during=fail)
    assert engine.ask() is engine.clients[0]


def test_each_request_carries_what_its_caller_holds(
    lasting: Callable[..., EngineLoop],
) -> None:
    lasting()
    who: ContextVar[str] = ContextVar("who")

    async def request() -> str:
        found = who.get()
        who.set("somebody else")
        await asyncio.sleep(0.001)
        return found

    def ask(name: str) -> str:
        who.set(name)
        return run_blocking(request)

    names = [f"person-{n}" for n in range(40)]
    with ThreadPoolExecutor(4) as threads:
        assert list(threads.map(ask, names)) == names


@pytest.mark.parametrize("beside", [False, True])
def test_a_request_that_waits_for_another_one_is_refused(
    lasting: Callable[..., EngineLoop], beside: bool
) -> None:
    """Also from a thread that the request started, because it waits for the thread."""
    lasting(1)
    engine = Connected()

    async def nested() -> None:
        if beside:
            await asyncio.to_thread(engine.ask)
        else:
            engine.ask()

    with pytest.raises(EngineLoopRefused) as refused:
        engine.ask(during=nested)
    assert refused.value.code == "ENGINE_LOOP_WAITS_FOR_ITSELF"
    assert engine.ask() is engine.clients[0]


def test_a_loop_that_stops_takes_no_request_and_says_what_it_does_not_know(
    lasting: Callable[..., EngineLoop], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "CLOSE_WAIT_S", 0.1)
    loop, engine, begun = lasting(), Connected(), threading.Event()
    runs: list[int] = []

    async def hang() -> None:
        runs.append(1)
        begun.set()
        await asyncio.Event().wait()

    async def short() -> None:
        await asyncio.sleep(0.03)

    with ThreadPoolExecutor(3) as threads:
        slow = threads.submit(engine.ask, during=hang)
        assert begun.wait(5)
        quick = threads.submit(engine.ask, during=short)
        time.sleep(0.01)
        closing = threads.submit(loop.close)
        assert quick.result(5) is engine.clients[1]  # it had the time to end
        with pytest.raises(EngineAnswerLost):
            slow.result(5)
        closing.result(5)
    with pytest.raises(EngineLoopRefused) as refused:
        engine.ask()
    assert refused.value.code == "ENGINE_LOOP_CLOSED"
    assert runs == [1] and all(client.closed for client in engine.clients)


def test_a_process_has_one_loop_at_a_time(
    lasting: Callable[..., EngineLoop],
) -> None:
    first = lasting()
    with pytest.raises(RuntimeError, match="already"):
        lasting()
    first.close()
    assert lasting().state is LoopState.OPEN


def test_a_connection_that_does_not_close_leaves_a_closed_loop() -> None:
    class Stuck:
        @contextlib.asynccontextmanager
        async def lent(self) -> AsyncIterator[None]:
            yield

        async def close(self) -> None:
            raise OSError("no")

    loop = EngineLoop(Stuck(), 1)
    loop.start()
    with pytest.raises(OSError, match="no"):
        loop.close()
    assert loop.state is LoopState.CLOSED
