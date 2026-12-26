"""One lasting loop for the engine requests of code that waits (ARBORA-HOST-R053.6).

Synchronous code asks the engine many times during one agent run. Its requests run here,
on one loop in one thread, instead of on a new loop with a new connection for each. The
host starts it and closes it. Rights go with each request, as in any other loop: the
context of the caller is the context of its request.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import threading
from collections.abc import Callable, Coroutine, Iterator, Mapping
from contextvars import ContextVar
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

__all__ = [
    "CLOSE_WAIT_S",
    "ENGINE_LOOP",
    "EngineAnswerLost",
    "EngineLoop",
    "EngineLoopRefused",
    "EngineLoopSlot",
    "KeptConnections",
    "LoopEvent",
    "LoopState",
    "LoopTransitionRefused",
    "transition",
]

#: How long the requests at work may still take when arbora stops.
CLOSE_WAIT_S = 5.0


class LoopState(StrEnum):
    STARTING = "starting"
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"


class LoopEvent(StrEnum):
    STARTED = "started"
    CLOSE = "close"
    ENDED = "ended"


_S, _E = LoopState, LoopEvent

EDGES: Mapping[tuple[LoopState, LoopEvent], LoopState] = MappingProxyType(
    {
        (_S.STARTING, _E.STARTED): _S.OPEN,
        (_S.OPEN, _E.CLOSE): _S.CLOSING,
        (_S.CLOSING, _E.ENDED): _S.CLOSED,
    }
)


class LoopTransitionRefused(RuntimeError):
    """An event that the state of the loop does not accept; nothing changes."""

    code = "ENGINE_LOOP_TRANSITION_ILLEGAL"

    def __init__(self, state: LoopState, event: LoopEvent) -> None:
        super().__init__(f"{self.code}: {event} in {state}")


def transition(state: LoopState, event: LoopEvent) -> LoopState:
    try:
        return EDGES[state, event]
    except KeyError:
        raise LoopTransitionRefused(state, event) from None


class EngineLoopRefused(RuntimeError):
    """The request was not sent."""

    def __init__(self, code: str, why: str) -> None:
        self.code = code
        super().__init__(f"{code}: {why}")


class EngineAnswerLost(ConnectionError):
    """The request may have been sent, and nobody knows its answer."""

    code = "ENGINE_ANSWER_LOST"


class KeptConnections(Protocol):
    """The connections of the loop; every method runs on it."""

    def lent(self) -> contextlib.AbstractAsyncContextManager[None]:
        """The engine clients in this block belong to one request alone."""

    async def close(self) -> None:
        """Close every connection."""


#: Set in a request of the loop, and in every thread that it starts.
_INSIDE: ContextVar[bool] = ContextVar("arbora_inside_engine_loop", default=False)


class EngineLoop:
    """One thread with one loop, and the connections that stay open between requests."""

    def __init__(self, connections: KeptConnections, at_once: int) -> None:
        self._connections = connections
        self._slots = asyncio.Semaphore(at_once)
        self._at_work: set[asyncio.Task[Any]] = set()
        self._lock = threading.Lock()
        self._state = _S.STARTING
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._serve, name="engine-loop", daemon=True
        )

    @property
    def state(self) -> LoopState:
        return self._state

    def _fire(self, event: LoopEvent) -> None:
        self._state = transition(self._state, event)

    def _serve(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    def start(self) -> None:
        with self._lock:
            self._fire(_E.STARTED)
            self._thread.start()

    def run[Answer](self, request: Callable[[], Coroutine[Any, Any, Answer]]) -> Answer:
        """Wait for one request; who is interrupted meanwhile ends it.

        Raises:
            EngineLoopRefused: nothing was sent, because arbora stops or because the
                caller is itself a request of this loop, which would wait for itself.
            EngineAnswerLost: arbora stopped while the request was at work.
        """
        if _INSIDE.get():
            raise EngineLoopRefused(
                "ENGINE_LOOP_WAITS_FOR_ITSELF",
                "a request to the engine can not wait for another one in its own loop",
            )
        with self._lock:
            if self._state is not _S.OPEN:
                raise EngineLoopRefused("ENGINE_LOOP_CLOSED", "arbora stops")
            # It takes the context of this thread along, and with it the session.
            answer = asyncio.run_coroutine_threadsafe(self._one(request), self._loop)
        try:
            return answer.result()
        except concurrent.futures.CancelledError:
            raise EngineAnswerLost(
                "arbora stopped before the engine answered"
            ) from None
        finally:
            answer.cancel()  # no effect on one that has ended

    async def _one[Answer](
        self, request: Callable[[], Coroutine[Any, Any, Answer]]
    ) -> Answer:
        _INSIDE.set(True)
        with self._working():
            async with self._slots, self._connections.lent():
                return await request()

    @contextlib.contextmanager
    def _working(self) -> Iterator[None]:
        task = asyncio.current_task()
        assert task is not None
        self._at_work.add(task)
        try:
            yield
        finally:
            self._at_work.discard(task)

    def close(self) -> None:
        """Take no request any more, end those at work, then close the connections."""
        with self._lock:
            self._fire(_E.CLOSE)
        try:
            asyncio.run_coroutine_threadsafe(self._drain(), self._loop).result()
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join()
            with self._lock:
                self._fire(_E.ENDED)

    async def _drain(self) -> None:
        at_work = set(self._at_work)
        if at_work:
            _, late = await asyncio.wait(at_work, timeout=CLOSE_WAIT_S)
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)
        await self._connections.close()


class EngineLoopSlot:
    """The loop of the host of this process; a process without a host has none."""

    def __init__(self) -> None:
        self._loop: EngineLoop | None = None

    @property
    def loop(self) -> EngineLoop | None:
        """A loop that was closed stays here and refuses, because its host has stopped."""
        return self._loop

    def open(self, loop: EngineLoop) -> None:
        """The host starts its loop; it is the one that closes it."""
        if self._loop is not None and self._loop.state is not _S.CLOSED:
            raise RuntimeError("this process has an engine loop already")
        loop.start()
        self._loop = loop

    def close(self) -> None:
        if self._loop is not None and self._loop.state is _S.OPEN:
            self._loop.close()


ENGINE_LOOP = EngineLoopSlot()
