"""The first answer of each configured server, one state machine per server (ARBORA-FLEET-R101.30.1).

A server is asked once at the start. One that does not answer is ``silent``: it is asked
again with a growing, bounded pause until it answers, is not to be asked any more, or
arbora stops. One that is ``gone`` returns when its refused listener key was replaced. The onboarding waits here for both, on its own thread.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future
from enum import StrEnum
from types import MappingProxyType

__all__ = [
    "ANSWER_EDGES",
    "INITIAL",
    "TERMINALS",
    "AnswerEvent",
    "AnswerState",
    "AnswerTransitionRefused",
    "FirstAnswers",
    "transition",
]


class AnswerState(StrEnum):
    ASKING = "asking"
    SILENT = "silent"
    ANSWERED = "answered"
    GONE = "gone"
    STOPPED = "stopped"


class AnswerEvent(StrEnum):
    ANSWER = "answer"
    NO_ANSWER = "no_answer"
    LEAVE = "leave"
    RETURN = "return"
    STOP = "stop"


_S, _E = AnswerState, AnswerEvent

INITIAL = _S.ASKING
TERMINALS = (_S.ANSWERED, _S.STOPPED)

#: Every legal move. ``answer`` comes once the release of the server was checked.
ANSWER_EDGES: Mapping[tuple[AnswerState, AnswerEvent], AnswerState] = MappingProxyType(
    {
        (_S.ASKING, _E.ANSWER): _S.ANSWERED,
        (_S.ASKING, _E.NO_ANSWER): _S.SILENT,
        (_S.ASKING, _E.STOP): _S.STOPPED,
        (_S.SILENT, _E.ANSWER): _S.ANSWERED,
        (_S.SILENT, _E.LEAVE): _S.GONE,
        (_S.SILENT, _E.STOP): _S.STOPPED,
        (_S.GONE, _E.RETURN): _S.SILENT,
        (_S.GONE, _E.STOP): _S.STOPPED,
    }
)


class AnswerTransitionRefused(RuntimeError):
    """An event that the state of a server does not accept; nothing changes."""

    code = "ANSWER_TRANSITION_ILLEGAL"
    machine = "first_answer"

    def __init__(self, from_state: AnswerState, event: AnswerEvent) -> None:
        self.from_state = from_state
        self.event = event
        super().__init__(
            f"{self.code}: machine={self.machine} from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(current: AnswerState, event: AnswerEvent) -> AnswerState:
    """The one function that decides a move of one server."""
    try:
        return ANSWER_EDGES[current, event]
    except KeyError:
        raise AnswerTransitionRefused(current, event) from None


class FirstAnswers:
    """The servers of one start; :meth:`fire` is the only writer. Safe on any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[str, AnswerState] = {}
        #: Resolved once the names are known, and per server at its next move.
        self._listed: Future[None] = Future()
        self._moves: dict[str, Future[None]] = {}
        #: Called when a server answers that was silent.
        self.late_answer: Callable[[], None] = lambda: None

    def expect(self, names: Iterable[str]) -> None:
        """These servers are asked now; every other one is none of this start's."""
        with self._lock:
            self._states = dict.fromkeys(names, INITIAL)
            self._moves = {name: Future() for name in self._states}
        self._listed.set_result(None)

    def state(self, name: str) -> AnswerState | None:
        """Where a server is; ``None`` for one that this start does not ask."""
        return self._states.get(name)

    def fire(self, name: str, event: AnswerEvent) -> None:
        with self._lock:
            before = self._states[name]
            self._states[name] = transition(before, event)
            moved, self._moves[name] = self._moves[name], Future()
        if before is _S.SILENT and self._states[name] is _S.ANSWERED:
            self.late_answer()
        moved.set_result(None)

    def end(self, name: str, *, stopped: bool) -> None:
        """A silent server is not asked again: arbora stops, or no longer serves it."""
        self.fire(name, _E.STOP if stopped else _E.LEAVE)

    def stop(self) -> None:
        """Nobody is asked any more: release everybody who still waits."""
        if not self._listed.done():
            self.expect(())
        for name in [n for n, state in self._states.items() if state not in TERMINALS]:
            self.fire(name, _E.STOP)

    async def _left(
        self, name: str, waiting: tuple[AnswerState, ...]
    ) -> AnswerState | None:
        """The state of a server once it is none of ``waiting``."""
        await asyncio.shield(asyncio.wrap_future(self._listed))
        while True:
            with self._lock:
                state, moves = self._states.get(name), self._moves.get(name)
            if state not in waiting or moves is None:
                return state
            await asyncio.shield(asyncio.wrap_future(moves))

    async def first(self, name: str) -> bool:
        """Whether there is nothing to wait for, after the first try of the server.

        A server that this start does not ask, or no longer, holds nobody up.
        """
        return await self._left(name, (_S.ASKING,)) in (_S.ANSWERED, _S.GONE, None)

    async def later(self, name: str) -> bool:
        """Wait for a silent server; ``False`` when no answer will come."""
        return await self._left(name, (_S.ASKING, _S.SILENT)) is _S.ANSWERED
