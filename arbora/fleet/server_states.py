"""The state of each server of one start, and the waits for its next move.

One start asks every server on one thread; the onboarding and the calls wait on others.
Each machine over the servers brings its own table; what they share is here: one lock, one
writer, and a future for each server that ends with its next move.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Collection, Iterable
from concurrent.futures import Future
from enum import StrEnum

__all__ = ["ServerStates"]


class ServerStates[State: StrEnum, Event: StrEnum]:
    """The servers of one start; :meth:`fire` is the only writer. Safe on any thread."""

    def __init__(
        self, transition: Callable[[State, Event], State], initial: State
    ) -> None:
        self._transition, self._initial = transition, initial
        self._lock = threading.Lock()
        self._states: dict[str, State] = {}
        #: Resolved once the names are known, and per server at its next move.
        self._listed: Future[None] = Future()
        self._moves: dict[str, Future[None]] = {}

    def expect(self, names: Iterable[str]) -> None:
        """These servers are asked now; every other one is none of this start's."""
        with self._lock:
            self._states = dict.fromkeys(names, self._initial)
            self._moves = {name: Future() for name in self._states}
        self._listed.set_result(None)

    def state(self, name: str) -> State | None:
        """Where a server is; ``None`` for one that this start does not ask."""
        return self._states.get(name)

    def fire(self, name: str, event: Event) -> State:
        """Move one server; returns the state before."""
        with self._lock:
            before = self._states[name]
            self._states[name] = self._transition(before, event)
            moved, self._moves[name] = self._moves[name], Future()
        moved.set_result(None)
        return before

    def move(self, name: str, event: Event, *states: State) -> bool:
        """Send ``event`` to a server that is in one of ``states``; whether it was."""
        there = self.state(name) in states
        if there:
            self.fire(name, event)
        return there

    def end_all(self, event: Event, over: Collection[State]) -> None:
        """Send ``event`` to every server that is in none of the states ``over``."""
        if not self._listed.done():
            self.expect(())
        for name in [n for n, state in self._states.items() if state not in over]:
            self.fire(name, event)

    async def _left(self, name: str, waiting: Collection[State]) -> State | None:
        """The state of a server once it is none of ``waiting``."""
        await asyncio.shield(asyncio.wrap_future(self._listed))
        while True:
            with self._lock:
                state, moves = self._states.get(name), self._moves.get(name)
            if state not in waiting or moves is None:
                return state
            await asyncio.shield(asyncio.wrap_future(moves))
