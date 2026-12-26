"""The stop of a working run that its person asked for (ARBORA-OPS-R021.4.5.1.2.1).

The engine keeps the lease of a working run when a cancel arrives and notes the request.
``RunStops`` tells the worker in this process at once. A worker in another process reads
the note with its next renewal.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from arbora.agent_runs import RUN_STOP

from .run_worker import CANCELLED, RunWorker, RunWorkerRefused

__all__ = ["RunStop", "RunStops"]


class RunStop:
    """One working run that can be told to stop, from any thread."""

    def __init__(self, worker: RunWorker | None) -> None:
        self._worker = worker
        self._lock = threading.Lock()
        self._asked = False
        self._over = False
        self._end: Callable[[], Any] | None = None
        #: Resolved when the run has ended and its outcome is on the record.
        self.ended: concurrent.futures.Future[None] = concurrent.futures.Future()

    def ask(self) -> None:
        """Let no later effect through, and end the body at its next await.

        A body that is over keeps its outcome: there is nothing left to stop.
        """
        with self._lock:
            if self._over:
                return
            self._asked = True
            end = self._end
            if self._worker is not None:
                self._worker.stop(CANCELLED)
        if end is not None:
            end()

    def _begin(self, end: Callable[[], Any]) -> None:
        with self._lock:
            if self._asked:
                raise RunWorkerRefused(CANCELLED)
            self._end = end

    def _finish(self) -> None:
        with self._lock:
            self._end, self._over = None, True

    def check(self) -> None:
        """Raise when the stop was asked before the body was over."""
        with self._lock:
            if self._asked:
                raise RunWorkerRefused(CANCELLED)

    def _check_own(self) -> None:
        """A run without a worker that went on after its stop did not succeed.

        A run with a worker says so itself: its worker knows the first reason.
        """
        if self._worker is None:
            self.check()

    @asynccontextmanager
    async def stoppable(self) -> AsyncIterator[None]:
        """Run the body until it ends or a stop is asked; a stop raises its reason."""
        body = asyncio.current_task()
        assert body is not None
        loop = asyncio.get_running_loop()
        inside, stopped = True, False

        def end() -> None:
            nonlocal stopped
            if inside and not stopped:
                stopped = True
                body.cancel()

        around = RUN_STOP.get()

        def stopped_here_or_above() -> None:
            around()
            self.check()

        working = RUN_STOP.set(stopped_here_or_above)
        try:
            self._begin(lambda: loop.call_soon_threadsafe(end))
            yield
            self._finish()
            self._check_own()
        except asyncio.CancelledError:
            if not stopped:
                raise
            raise RunWorkerRefused(CANCELLED) from None
        finally:
            inside = False
            RUN_STOP.reset(working)
            self._finish()
            if stopped:
                body.uncancel()


class RunStops:
    """The runs that this process works on now, by their work item."""

    def __init__(self) -> None:
        self._runs: dict[str, RunStop] = {}

    @contextmanager
    def working(self, item_id: str, worker: RunWorker | None) -> Iterator[RunStop]:
        """Hold the run as stoppable until its outcome is on the record."""
        stop = self._runs[item_id] = RunStop(worker)
        try:
            yield stop
        finally:
            if self._runs.get(item_id) is stop:
                del self._runs[item_id]
            stop.ended.set_result(None)

    async def stop(self, item_id: str, *, wait_s: float) -> bool:
        """Stop a run of this process; whether it ended within ``wait_s`` seconds."""
        stop = self._runs.get(item_id)
        if stop is None:
            return False
        stop.ask()
        ended = asyncio.wrap_future(stop.ended)
        done, _waiting = await asyncio.wait({ended}, timeout=wait_s)
        return bool(done)
