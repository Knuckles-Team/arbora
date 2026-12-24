"""The kept copy of the engine's catalog, and the one read that renews it (ARBORA-FLEET-R067.3).

A copy has five states. ``CatalogCopy._fire`` is the only writer of the state, and one table
holds every move. One read runs at a time for everybody who waits, on whatever thread it was
begun: a caller that runs out of time leaves the read alone, and the next caller takes it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import Future
from enum import StrEnum
from functools import partial
from types import MappingProxyType
from typing import Any, Final

__all__ = [
    "COPY_EDGES",
    "COPY_INITIAL",
    "CatalogCopy",
    "CopyEvent",
    "CopyState",
    "CopyTransitionRefused",
    "copy_transition",
]

logger = logging.getLogger(__name__)

#: A copy older than its time is still served, while one read runs, up to this many times
#: as old; past that a caller waits for the read.
STALE_SERVE_FACTOR: Final = 3.0


class CopyState(StrEnum):
    """What this process holds of the catalog."""

    NOTHING_READ = "nothing_read"
    READING = "reading"
    READ = "read"
    READING_AGAIN = "reading_again"
    FORGOTTEN = "forgotten_while_reading"


class CopyEvent(StrEnum):
    """What happens to the copy."""

    BEGIN = "begin"
    DONE = "done"
    #: The read failed, and no change is known: the present copy stays.
    FAILED = "failed"
    #: The read failed, and somebody asked for it because something had changed.
    FAILED_AFTER_CHANGE = "failed_after_change"
    #: Something that the copy or the running read shows was taken away.
    FORGET = "forget"


_S, _E = CopyState, CopyEvent
COPY_INITIAL = _S.NOTHING_READ
COPY_EDGES: Mapping[tuple[CopyState, CopyEvent], CopyState] = MappingProxyType(
    {
        (_S.NOTHING_READ, _E.BEGIN): _S.READING,
        (_S.NOTHING_READ, _E.FORGET): _S.NOTHING_READ,
        (_S.READING, _E.DONE): _S.READ,
        (_S.READING, _E.FAILED): _S.NOTHING_READ,
        (_S.READING, _E.FAILED_AFTER_CHANGE): _S.NOTHING_READ,
        (_S.READING, _E.FORGET): _S.FORGOTTEN,
        (_S.READ, _E.BEGIN): _S.READING_AGAIN,
        (_S.READ, _E.FORGET): _S.NOTHING_READ,
        (_S.READING_AGAIN, _E.DONE): _S.READ,
        (_S.READING_AGAIN, _E.FAILED): _S.READ,
        (_S.READING_AGAIN, _E.FAILED_AFTER_CHANGE): _S.NOTHING_READ,
        (_S.READING_AGAIN, _E.FORGET): _S.FORGOTTEN,
        (_S.FORGOTTEN, _E.DONE): _S.NOTHING_READ,
        (_S.FORGOTTEN, _E.FAILED): _S.NOTHING_READ,
        (_S.FORGOTTEN, _E.FAILED_AFTER_CHANGE): _S.NOTHING_READ,
        (_S.FORGOTTEN, _E.FORGET): _S.FORGOTTEN,
    }
)
#: The states that hold a catalog which may be served.
_KEEPS = frozenset({_S.READ, _S.READING_AGAIN})


class CopyTransitionRefused(RuntimeError):
    """An event that the state does not accept; the state does not change."""

    code = "CATALOG_COPY_TRANSITION_ILLEGAL"
    machine = "catalog_copy"

    def __init__(self, state: CopyState, event: CopyEvent) -> None:
        self.from_state, self.event = state, event

    def __str__(self) -> str:
        return f"{self.code}: state {self.from_state.value}, event {self.event.value}"


def copy_transition(state: CopyState, event: CopyEvent) -> CopyState:
    """The one function that decides a move."""
    try:
        return COPY_EDGES[(state, event)]
    except KeyError:
        raise CopyTransitionRefused(state, event) from None


class _Read[T]:
    """One running read; its end is seen on every thread and cancelled by no caller."""

    def __init__(self) -> None:
        #: The catalog, or ``None`` when it may not be used and the next read counts.
        self.end: Future[T | None] = Future()
        self.end.set_running_or_notify_cancel()
        self.after_change = False
        self.task: asyncio.Task[T] | None = None

    def stop(self) -> None:
        """End a read whose result nobody may use, on the thread that runs it."""
        task = self.task
        if task is not None:
            with contextlib.suppress(RuntimeError):  # that thread is over already
                task.get_loop().call_soon_threadsafe(task.cancel)


class CatalogCopy[T]:
    """The copy for one reader's authority and one set of kinds."""

    def __init__(
        self,
        read: Callable[[], Coroutine[Any, Any, T]],
        renewed: Callable[[CatalogCopy[T]], None] = lambda _copy: None,
    ) -> None:
        self.state = COPY_INITIAL
        self._whole_read = read
        #: Told when a read that a change had asked for is over.
        self._renewed = renewed
        self._lock = threading.Lock()
        self._kept: tuple[float, T] | None = None
        self._running: _Read[T] | None = None

    def _fire(self, event: CopyEvent) -> None:
        self.state = copy_transition(self.state, event)
        if self.state not in _KEEPS:
            self._kept = None

    @property
    def kept(self) -> T | None:
        """The catalog that may be served now, however old."""
        kept = self._kept
        return None if kept is None else kept[1]

    @property
    def idle(self) -> bool:
        return self._running is None

    def forget(self) -> None:
        """Serve nothing that was read or is being read; who waits takes the next read."""
        with self._lock:
            self._fire(_E.FORGET)
            running = self._running
        if running is not None:
            running.stop()

    async def take(self, ttl_s: float) -> T:
        """The kept catalog, or the one of the running or of a new read."""
        with self._lock:
            kept = self._kept
        age = float("inf") if kept is None else time.monotonic() - kept[0]
        if kept is None or age >= ttl_s * STALE_SERVE_FACTOR:
            return await self._result(after_change=False)
        if age >= ttl_s:
            self._joined(after_change=False)
        return kept[1]

    async def advance(self, *, again: bool = False) -> bool:
        """Wait until one more read is over; whether it began after this call.

        A read that already runs may show the state before a change that the caller knows
        of. So the caller compares what it finds, and advances ``again`` when it is not
        enough. That second read is new for everybody who waited for the first, so they
        share it, and its failure too.
        """
        running = self._running
        if running is None or again:
            await self._result(after_change=True)
            return True
        with contextlib.suppress(Exception):  # the next read gives the answer
            await asyncio.wrap_future(running.end)
        return False

    async def newer(self) -> T:
        """A catalog whose read began after this call."""
        running = self._running
        if running is not None:
            with contextlib.suppress(Exception):
                await asyncio.wrap_future(running.end)
        return await self._result(after_change=True)

    async def _result(self, *, after_change: bool) -> T:
        """What the running or a new read gives; its failure goes to all who wait."""
        found = None
        while found is None:
            read = self._joined(after_change=after_change)
            found = await asyncio.wrap_future(read.end)
        return found

    def _joined(self, *, after_change: bool) -> _Read[T]:
        with self._lock:
            read = self._running or self._begun()
            read.after_change |= after_change
            return read

    def _begun(self) -> _Read[T]:
        self._fire(_E.BEGIN)
        read = self._running = _Read[T]()
        read.task = asyncio.get_running_loop().create_task(self._whole_read())
        read.task.add_done_callback(partial(self._ended, read))
        return read

    def _ended(self, read: _Read[T], task: asyncio.Task[T]) -> None:
        """Take the outcome; also of a read that was cancelled before its first step."""
        if (
            task.cancelled()
        ):  # forgotten, or its thread ends: who waits begins another one
            self._over(read, _failure(read), None)
            read.end.set_result(None)
            return
        fault = task.exception()
        if fault is not None:
            self._fail(read, fault)
            return
        catalog = task.result()
        read.end.set_result(catalog if self._over(read, _E.DONE, catalog) else None)

    def _fail(self, read: _Read[T], fault: BaseException) -> None:
        logger.warning("fleet catalog read failed: %s", type(fault).__name__)
        if self._over(read, _failure(read), None):
            read.end.set_exception(fault)
        else:
            read.end.set_result(None)

    def _over(self, read: _Read[T], event: CopyEvent, catalog: T | None) -> bool:
        """End the read; whether its outcome counts, so nothing was taken away meanwhile."""
        with self._lock:
            counts = self.state is not _S.FORGOTTEN
            self._fire(event)
            self._running = None
            if catalog is not None and counts:
                self._kept = (time.monotonic(), catalog)
        if read.after_change:
            self._renewed(self)
        return counts


def _failure(read: _Read[Any]) -> CopyEvent:
    return _E.FAILED_AFTER_CHANGE if read.after_change else _E.FAILED
