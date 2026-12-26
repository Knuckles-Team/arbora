"""The stop of a working run that its person asked for (ARBORA-OPS-R021.4.5.1.2.1).

The engine keeps the lease of a working run when a cancel arrives and notes the request.
``RunStops`` tells the worker in this process at once. A worker in another process reads
the note on the first run of the tree before its next step (ARBORA-CAPACITY-R756.5), and
that of the engine with its next renewal.

A stop of all agents (ARBORA-OPS-R022.2.36) ends the runs of this process at once. Every
other process looks for it every ``WATCH_S`` seconds while it works on a run.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from arbora import work_items
from arbora.agent_runs import RUN_STOP
from arbora.agent_stop import AgentStops
from arbora.security.proposer import proposer_of

from .agent_start import AgentStartRefused, root_of
from .run_worker import CANCELLED, RunWorker, RunWorkerRefused

__all__ = ["WATCH_S", "RunStop", "RunStops", "note_stop", "stop_anywhere"]

logger = logging.getLogger(__name__)
#: How often a process looks whether all agents of the person were stopped.
WATCH_S = 2.0


def _other_first(item: Mapping[str, Any], first: Callable[[], Any]) -> str:
    """The WorkItem of the first run above ``item``; empty when there is none."""
    found = first() if root_of(item, "") else None
    return "" if found is None else str(found["work_item_id"])


async def note_stop(
    engine: Any, item: Mapping[str, Any], first: Callable[[], Any]
) -> None:
    """Tell the process that works on ``item``, wherever it is, to stop it.

    ``first`` reads the first run of its tree, when that is another one. A first run that
    has ended needs no note: its steps have ended with it.
    """
    item_id = str(item["work_item_id"])
    root_id = await asyncio.to_thread(_other_first, item, first)
    await asyncio.to_thread(
        work_items.note_stop, engine, root_id or item_id, item_id=item_id
    )


class RunStop:
    """One working run that can be told to stop, from any thread."""

    def __init__(self, worker: RunWorker | None, session: Any = None) -> None:
        self._worker = worker
        #: For whom the run works.
        self.session = session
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

    def __init__(self, everywhere: AgentStops | None = None) -> None:
        self._runs: dict[str, RunStop] = {}
        #: The stop of all agents, as the record says it.
        self.everywhere = everywhere

    @contextmanager
    def working(
        self, item_id: str, worker: RunWorker | None, session: Any = None
    ) -> Iterator[RunStop]:
        """Hold the run as stoppable until its outcome is on the record."""
        stop = self._runs[item_id] = RunStop(worker, session)
        try:
            yield stop
        finally:
            if self._runs.get(item_id) is stop:
                del self._runs[item_id]
            stop.ended.set_result(None)

    def works_on(self, item_id: str) -> bool:
        """Whether this process works on the run."""
        return item_id in self._runs

    async def stop(self, item_id: str, *, wait_s: float) -> bool:
        """Stop a run of this process; whether it ended within ``wait_s`` seconds."""
        stop = self._runs.get(item_id)
        if stop is None:
            return False
        stop.ask()
        ended = asyncio.wrap_future(stop.ended)
        done, _waiting = await asyncio.wait({ended}, timeout=wait_s)
        return bool(done)

    def stop_all(self, session: Any, *, everybody: bool) -> int:
        """End the runs of this process that a stop of all agents means; their number."""
        person = proposer_of(session)[0]
        meant = [
            stop
            for stop in self._runs.values()
            if stop.session is not None
            and stop.session.tenant == session.tenant
            and (everybody or proposer_of(stop.session)[0] == person)
        ]
        for stop in meant:
            stop.ask()
        return len(meant)

    @asynccontextmanager
    async def watched(self, stop: RunStop) -> AsyncIterator[None]:
        """Look for a stop of all agents while the run works, also in a long call."""
        if self.everywhere is None or stop.session is None:
            yield
            return
        watch = asyncio.create_task(self._watch(self.everywhere, stop))
        try:
            yield
        finally:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)

    async def beside_runs[Told](
        self, session: Any, work: Callable[[], Awaitable[Told]]
    ) -> Told:
        """Work of an agent that has no run of its own; a stop of all agents ends it too.

        Raises:
            AgentStartRefused: all agents of the person are stopped, before or meanwhile.
        """
        with self.working(f"beside:{uuid.uuid4().hex}", None, session) as stop:
            try:
                async with self.watched(stop), stop.stoppable():
                    return await work()
            except RunWorkerRefused:
                raise AgentStartRefused("agents_stopped") from None

    @staticmethod
    async def _watch(everywhere: AgentStops, stop: RunStop) -> None:
        while True:
            await asyncio.sleep(WATCH_S)
            try:
                stopped = await everywhere.stopped(stop.session)
            except Exception:
                # The run itself asks before its next step and does not go on without an answer.
                logger.warning(
                    "the stop of all agents could not be read", exc_info=True
                )
                continue
            if stopped:
                stop.ask()
                return


async def stop_anywhere(
    stops: RunStops,
    engine: Any,
    item: Mapping[str, Any],
    first: Callable[[], Any],
    *,
    wait_s: float,
) -> None:
    """Stop ``item`` here, or tell the process that works on it when it is not here."""
    if not await stops.stop(str(item["work_item_id"]), wait_s=wait_s):
        await note_stop(engine, item, first)
