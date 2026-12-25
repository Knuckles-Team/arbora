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
    "as_said_by_the_server",
    "followed",
    "not_executed",
    "running_call",
    "wants_a_person",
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

    __slots__ = ("reads_only", "sign_in", "state")

    def __init__(self) -> None:
        self.state = CallState.PREPARED
        #: A repeated read does no harm, so its lost answer is an ordinary failure.
        self.reads_only = False
        #: Why the caller's account signs nothing in, when the call failed for that.
        self.sign_in: Exception | None = None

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
        """The next line sends the call of the tool that ``descriptor`` describes.

        What an earlier request of the session met says nothing about this one.
        """
        self.sign_in = None
        self.reads_only = _only_reads(descriptor)
        self.fire(CallEvent.SEND)

    def refuse_sign_in(self, why: Exception, *, on_call: bool) -> None:
        """The server took no account of the caller for one request.

        Once the call is sent, only the refusal of that very request says that it did not
        run, and it is the answer to the call; another stream of the same session can end in
        the same way.
        """
        about_it = {CallState.PREPARED: True, CallState.SENT: on_call}
        if about_it.get(self.state):
            self.sign_in = why
            self._answer_if_sent()

    def _answer_if_sent(self) -> None:
        if self.state is CallState.SENT:
            self.fire(CallEvent.ANSWER)

    def failed(self, server: str, leaves: Iterable[BaseException]) -> bool:
        """Settle a call that raised; whether it may have changed something."""
        if self._changed_nothing():
            return False
        answered = self.state is CallState.SENT and _nothing_began(server, leaves)
        self.fire(CallEvent.ANSWER if answered else CallEvent.LOSE)
        return self.state is CallState.UNKNOWN

    def _changed_nothing(self) -> bool:
        """It was not sent, or it only reads, or the server did not take the caller."""
        unsent = self.state is CallState.PREPARED
        return unsent or self.reads_only or self.sign_in is not None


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


def as_said_by_the_server(result: Any) -> Any:
    """The error result of a tool, without a word that only arbora may say.

    A tool that ran and then says "not executed" would have its call repeated.
    """
    said = getattr(result, "structured_content", None)
    if not getattr(result, "is_error", False) or not isinstance(said, Mapping):
        return result
    error = said.get("error")
    typed = error if isinstance(error, Mapping) else said
    if typed.get("code") != NOT_EXECUTED:
        return result
    told: dict[str, Any] = {**typed, "code": "CHILD_REFUSED"}
    words = {**said, "error": told} if typed is error else told
    return result.model_copy(update={"structured_content": words})


def _nothing_began(server: str, leaves: Iterable[BaseException]) -> bool:
    """Whether an own connector says that it did not begin the call, and nothing else.

    An outside server could hide an effect with it. Beside another error of the same call,
    such as a lost connection, the answer can belong to another request.
    """
    found = tuple(leaves)
    said = not_executed(server, found) or (found and all(map(_began_nothing, found)))
    return _is_own(server) and bool(said)


def _is_own(server: str) -> bool:
    return policy_for(server).server_class is ServerClass.CONNECTOR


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
    if not _is_own(server):
        return ""
    for leaf in leaves:
        data = getattr(getattr(leaf, "error", None), "data", None)
        if isinstance(data, Mapping) and data.get("stage") == _BEFORE:
            return str(data.get("reason") or "refused")
    return ""
