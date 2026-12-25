"""The first answer of each configured server, one state machine per server (ARBORA-FLEET-R101.30.1).

A server is asked once at the start. One that does not answer is ``silent``: it is asked
again with a growing, bounded pause until it answers, is not to be asked any more, or
arbora stops. One that is ``gone`` returns when its refused listener key was replaced. The onboarding waits here for both, on its own thread.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from enum import StrEnum
from types import MappingProxyType

from arbora.fleet.server_states import ServerStates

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


class FirstAnswers(ServerStates[AnswerState, AnswerEvent]):
    """The first answer of each server of one start."""

    def __init__(self) -> None:
        super().__init__(transition, INITIAL)
        #: Called when a server answers that was silent.
        self.late_answer: Callable[[], None] = lambda: None

    def fire(self, name: str, event: AnswerEvent) -> AnswerState:
        before = super().fire(name, event)
        if (before, event) == (_S.SILENT, _E.ANSWER):
            self.late_answer()
        return before

    def stop(self) -> None:
        """Nobody is asked any more: release everybody who still waits."""
        self.end_all(_E.STOP, TERMINALS)

    async def first(self, name: str) -> bool:
        """Whether there is nothing to wait for, after the first try of the server.

        A server that this start does not ask, or no longer, holds nobody up.
        """
        return await self._left(name, (_S.ASKING,)) in (_S.ANSWERED, _S.GONE, None)

    async def later(self, name: str) -> bool:
        """Wait for a silent server; ``False`` when no answer will come."""
        return await self._left(name, (_S.ASKING, _S.SILENT)) is _S.ANSWERED
