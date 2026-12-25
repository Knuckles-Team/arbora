"""What arbora knows about a connector call that brought no result (ARBORA-FLEET-R103.6).

Three answers are kept apart. *Not executed*: the connector refused before the call began
and says so. *Refused*: the connector answered with an error. *Unknown*: the call was sent
and no answer came that arbora can read, so a change may have happened.

What counts is where the call was when it failed, and not how the error looks: the same lost
answer comes as a closed connection, as a protocol error of the client library, as an error
page of a proxy or as cut text, and often past the line that sent the call.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Iterator, Mapping
from contextvars import ContextVar
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from mcp_types.jsonrpc import CONNECTION_CLOSED, INVALID_PARAMS, METHOD_NOT_FOUND

from arbora.api.registry import Effect
from arbora.fleet import child_resilience
from arbora.fleet.server_class import ServerClass, policy_for

__all__ = [
    "NOT_EXECUTED",
    "UNKNOWN",
    "CallEvent",
    "CallState",
    "ChildCall",
    "ChildCallTransitionIllegal",
    "followed",
    "not_executed",
    "running_call",
]

#: The connector refused before the call began; it can be asked for again.
NOT_EXECUTED = "CHILD_NOT_EXECUTED"
#: The call may have changed something. The journal keeps it open.
UNKNOWN = "INDETERMINATE"
_BEFORE = "before_effect"
#: The server says with these that it began nothing.
_NOTHING_BEGAN = frozenset({INVALID_PARAMS, METHOD_NOT_FOUND})


class CallState(StrEnum):
    """Where one call to a connector is."""

    #: The session opens and is checked; nothing was sent.
    PREPARED = "prepared"
    #: The call left arbora.
    SENT = "sent"
    #: The connector answered, with a result or with a refusal.
    ANSWERED = "answered"
    #: Nobody can say whether the call ran.
    UNKNOWN = "unknown"


class CallEvent(StrEnum):
    SEND = "send"
    ANSWER = "answer"
    LOSE = "lose"


_EDGES: Mapping[tuple[CallState, CallEvent], CallState] = MappingProxyType(
    {
        (CallState.PREPARED, CallEvent.SEND): CallState.SENT,
        (CallState.SENT, CallEvent.ANSWER): CallState.ANSWERED,
        (CallState.SENT, CallEvent.LOSE): CallState.UNKNOWN,
        # The answer came and was lost before arbora could give it on.
        (CallState.ANSWERED, CallEvent.LOSE): CallState.UNKNOWN,
    }
)


class ChildCallTransitionIllegal(RuntimeError):
    """An event that the state of the call does not allow."""

    code = "CHILD_CALL_TRANSITION_ILLEGAL"

    def __init__(self, state: CallState, event: CallEvent) -> None:
        super().__init__(f"{self.code}: {event} in {state}")
        self.machine, self.from_state, self.event = "child_call", state, event


class ChildCall:
    """One call to a connector, from the open session to its answer."""

    __slots__ = ("reads_only", "state")

    def __init__(self) -> None:
        self.state = CallState.PREPARED
        #: A repeated read does no harm, so its lost answer is an ordinary failure.
        self.reads_only = False

    def fire(self, event: CallEvent) -> None:
        """The one place where the state changes.

        Raises:
            ChildCallTransitionIllegal: the state has no such edge.
        """
        new = _EDGES.get((self.state, event))
        if new is None:
            raise ChildCallTransitionIllegal(self.state, event)
        self.state = new

    def send(self, descriptor: Any) -> None:
        """The next line sends the call of the tool that ``descriptor`` describes."""
        self.reads_only = _only_reads(descriptor)
        self.fire(CallEvent.SEND)

    def failed(self, leaves: Iterable[BaseException], *, refused: bool) -> bool:
        """Settle a call that raised; whether it may have changed something.

        ``refused`` says that an own connector named a refusal before the effect.
        """
        if self.state is CallState.PREPARED or self.reads_only:
            return False
        nothing_began = refused or any(map(_began_nothing, leaves))
        answered = self.state is CallState.SENT and nothing_began
        self.fire(CallEvent.ANSWER if answered else CallEvent.LOSE)
        return self.state is CallState.UNKNOWN


_CALL: ContextVar[ChildCall | None] = ContextVar("arbora_child_call", default=None)


@contextlib.contextmanager
def followed() -> Iterator[ChildCall]:
    """Follow the one call that is made inside, from outside of its session.

    A dropped connection ends the session's own tasks, so its error can miss every block
    around the line that sent the call.
    """
    call = ChildCall()
    token = _CALL.set(call)
    try:
        yield call
    finally:
        _CALL.reset(token)


def running_call() -> ChildCall:
    """The call that is followed; a new one when nobody follows it."""
    return _CALL.get() or ChildCall()


def _began_nothing(exc: BaseException) -> bool:
    """Whether the server's own answer says that it did not begin the call."""
    code = getattr(getattr(exc, "error", None), "code", None)
    if not isinstance(exc, child_resilience.MCPError) or code == CONNECTION_CLOSED:
        return False
    return code in _NOTHING_BEGAN or child_resilience.is_session_dead(exc)


def _only_reads(descriptor: Any) -> bool:
    from arbora.fleet.gateway_ops import annotation_effect

    try:
        declared = annotation_effect(getattr(descriptor, "annotations", None))[0]
    except (TypeError, ValueError):
        return False
    return declared is Effect.READ


#: The connector wants a person to look at the call; arbora had approved it by itself.
_WANTS_A_PERSON = frozenset(
    {"approval_standing_not_accepted", "approval_standing_moves_money"}
)
_SAID = MappingProxyType(
    dict.fromkeys(
        _WANTS_A_PERSON,
        "this connector takes no approval that was given beforehand; "
        "ask for the call again, then a person decides it",
    )
)


def wants_a_person(server: str, exc: BaseException) -> bool:
    """Whether the connector refused because nobody had looked at the call."""
    return not_executed(server, child_resilience._exc_leaves(exc)) in _WANTS_A_PERSON


def in_words(reason: str) -> str:
    """What the caller reads for the connector's own refusal code."""
    said = _SAID.get(reason)
    return f"{reason}: {said}" if said else reason


def not_executed(server: str, leaves: Iterable[BaseException]) -> str:
    """Why the connector did not begin the call, in its own word; else empty.

    Only an own connector is believed: an outside server could hide an effect with it.
    """
    if policy_for(server).server_class is not ServerClass.CONNECTOR:
        return ""
    for leaf in leaves:
        data = getattr(getattr(leaf, "error", None), "data", None)
        if isinstance(data, Mapping) and data.get("stage") == _BEFORE:
            return str(data.get("reason") or "refused")
    return ""
