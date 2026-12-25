"""A server that arbora knows shows its release first, and its lists later (ARBORA-FLEET-R101.30.2).

An earlier start has proven the release of a connector, imported its pack and read it back
from the engine. When the server names the same release again, the pack that arbora holds
says everything about it. So the handshake asks for the release evidence only. The server
is listed as soon as the engine confirms the pack, and nobody's call goes to it before the
proof of this start is there. Its own lists are compared with the pack afterwards, for a few
servers at a time and without being asked.

Until that comparison nothing the server says makes a rule milder: the stored pack, its
effects and its approval rules count. Nothing here is stored, so a start that ends before
the comparison has compared nothing, and the next start compares.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import Future
from contextvars import ContextVar
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.fleet.configured_fleet import ConfiguredView, release_digest
from arbora.fleet.not_ready import refuse_silent
from arbora.fleet.pack_showing import ShowEvent, event_of
from arbora.fleet.server_registry import registry_view
from arbora.fleet.server_states import ServerStates

__all__ = [
    "INITIAL",
    "PROOF_WAIT_S",
    "RELEASE_EDGES",
    "TERMINALS",
    "UNPROVEN_STATES",
    "ReleaseEvent",
    "ReleaseFirst",
    "ReleaseState",
    "ReleaseTransitionRefused",
    "asks_for_the_proof",
    "install_release_first",
    "is_recorded",
    "known_release",
    "note_compared",
    "refuse_unproven",
    "release_state",
    "transition",
    "wait_for_proofs",
]

#: How long a call waits for the proof of its server before it is refused for now.
PROOF_WAIT_S = 5.0


class ReleaseState(StrEnum):
    #: Listed from the stored pack; the proof of this start is still to come.
    PROVING = "proof_running"
    #: The server did not answer yet; it is asked again.
    SILENT = "silent"
    #: It names the known release; its lists were not read in this start.
    NOT_COMPARED = "not_compared"
    COMPARING = "comparing"
    EQUAL = "equal"
    DIFFERENT = "different"
    #: It was proven and then did not give its lists; it is asked again.
    UNREACHABLE = "unreachable"
    #: It names another release or none, so everything is asked at once.
    ASKED_IN_FULL = "asked_in_full"
    #: Its proof failed, and it is out of service.
    REFUSED = "refused"
    #: It is not asked any more: not served, or its listener key was refused.
    GONE = "gone"
    STOPPED = "stopped"


class ReleaseEvent(StrEnum):
    PROVEN = "proven"
    NO_ANSWER = "no_answer"
    OTHER = "other_release"
    REFUSE = "refuse"
    COMPARE = "compare"
    SAME = "same"
    DIFFERS = "differs"
    LEAVE = "leave"
    RETURN = "return"
    STOP = "stop"


_S, _E = ReleaseState, ReleaseEvent

INITIAL = _S.PROVING
#: Nothing goes to a server in these states except the question for its proof.
UNPROVEN_STATES = (_S.PROVING, _S.SILENT)
TERMINALS = (
    _S.EQUAL,
    _S.DIFFERENT,
    _S.ASKED_IN_FULL,
    _S.REFUSED,
    _S.STOPPED,
)

RELEASE_EDGES: Mapping[tuple[ReleaseState, ReleaseEvent], ReleaseState] = (
    MappingProxyType(
        {
            (_S.PROVING, _E.PROVEN): _S.NOT_COMPARED,
            (_S.PROVING, _E.NO_ANSWER): _S.SILENT,
            (_S.PROVING, _E.OTHER): _S.ASKED_IN_FULL,
            (_S.PROVING, _E.REFUSE): _S.REFUSED,
            (_S.PROVING, _E.STOP): _S.STOPPED,
            (_S.SILENT, _E.PROVEN): _S.NOT_COMPARED,
            (_S.SILENT, _E.OTHER): _S.ASKED_IN_FULL,
            (_S.SILENT, _E.REFUSE): _S.REFUSED,
            (_S.SILENT, _E.LEAVE): _S.GONE,
            (_S.SILENT, _E.STOP): _S.STOPPED,
            (_S.NOT_COMPARED, _E.COMPARE): _S.COMPARING,
            (_S.NOT_COMPARED, _E.LEAVE): _S.GONE,
            (_S.NOT_COMPARED, _E.STOP): _S.STOPPED,
            (_S.COMPARING, _E.SAME): _S.EQUAL,
            (_S.COMPARING, _E.DIFFERS): _S.DIFFERENT,
            (_S.COMPARING, _E.OTHER): _S.ASKED_IN_FULL,
            (_S.COMPARING, _E.NO_ANSWER): _S.UNREACHABLE,
            (_S.COMPARING, _E.STOP): _S.STOPPED,
            (_S.UNREACHABLE, _E.COMPARE): _S.COMPARING,
            (_S.UNREACHABLE, _E.LEAVE): _S.GONE,
            (_S.UNREACHABLE, _E.STOP): _S.STOPPED,
            (_S.GONE, _E.RETURN): _S.SILENT,
            (_S.GONE, _E.STOP): _S.STOPPED,
        }
    )
)


class ReleaseTransitionRefused(RuntimeError):
    """An event that the state of a server does not accept; nothing changes."""

    code = "RELEASE_FIRST_TRANSITION_ILLEGAL"

    def __init__(self, from_state: ReleaseState, event: ReleaseEvent) -> None:
        self.from_state, self.event = from_state, event
        super().__init__(
            f"{self.code}: machine=release_first from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(current: ReleaseState, event: ReleaseEvent) -> ReleaseState:
    """The one function that decides a move of one server."""
    try:
        return RELEASE_EDGES[current, event]
    except KeyError:
        raise ReleaseTransitionRefused(current, event) from None


class ReleaseFirst(ServerStates[ReleaseState, ReleaseEvent]):
    """The servers of one start whose pack arbora holds from a proven release."""

    def __init__(self, known: Callable[[str], str]) -> None:
        super().__init__(transition, INITIAL)
        self._known = known
        self._wanted: dict[str, Future[None]] = {}

    def expect(self, names: Iterable[str]) -> None:
        """Take the servers with a known release; every other one is asked as before."""
        recorded = [name for name in names if self._known(name)]
        self._wanted = {name: Future() for name in recorded}
        super().expect(recorded)

    def is_known(self, name: str, evidence: str) -> bool:
        return bool(evidence) and self._known(name) == release_digest(evidence)

    def is_unproven(self, name: str) -> bool:
        return self.state(name) in UNPROVEN_STATES

    def is_silent(self, name: str) -> bool:
        return self.state(name) is _S.SILENT

    def leave(self, name: str) -> None:
        """This server is not asked any more."""
        waiting = (_S.SILENT, _S.NOT_COMPARED, _S.UNREACHABLE)
        self.move(name, _E.LEAVE, *waiting)

    def stop(self) -> None:
        self.end_all(_E.STOP, TERMINALS)

    def _want(self, name: str) -> None:
        with self._lock:
            wanted = self._wanted.get(name)
            if wanted is not None and not wanted.done():
                wanted.set_result(None)

    async def wanted(self, name: str) -> None:
        """Return once somebody waits for this server; it then goes before the others."""
        wanted = self._wanted.get(name)
        if wanted is None:
            await asyncio.Future()
        else:
            await asyncio.shield(asyncio.wrap_future(wanted))

    async def proven(self, name: str) -> None:
        """Wait for the proof of one server, for a bounded time.

        One that did not answer is not waited for: a new try can take minutes.
        """
        if self.state(name) is _S.PROVING:
            self._want(name)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._left(name, (_S.PROVING,)), PROOF_WAIT_S)


def known_release(name: str) -> str:
    """The release that the record of a connector names for its present address."""
    view = registry_view()
    return view.recorded_release(name)[0] if isinstance(view, ConfiguredView) else ""


def install_release_first(known: ReleaseFirst) -> None:
    """From now on the calls wait for the proofs of this start."""
    view = registry_view()
    if isinstance(view, ConfiguredView):
        view.release_first = known


def _of_this_start() -> ReleaseFirst | None:
    view = registry_view()
    return view.release_first if isinstance(view, ConfiguredView) else None


def release_state(name: str) -> ReleaseState | None:
    """Where a server is; ``None`` for one that this start asks for everything."""
    known = _of_this_start()
    return known.state(name) if known is not None else None


async def wait_for_proofs(names: Iterable[str]) -> None:
    """Wait until the servers of a call are proven, all at the same time."""
    known = _of_this_start()
    if known is None:
        return
    waiting = [name for name in names if known.is_unproven(name)]
    await asyncio.gather(*map(known.proven, waiting))


def is_recorded(name: str, row: Any) -> bool:
    """Whether the engine holds and shows exactly the pack that the record names."""
    view = registry_view()
    if row is None or not isinstance(view, ConfiguredView):
        return False
    digest = view.recorded_release(name)[1]
    same = bool(digest) and str(getattr(row.head, "pack_digest", "")) == digest
    return same and row.approved and event_of(row) is ShowEvent.SHOWN


def note_compared(name: str, *, differs: bool) -> None:
    """The onboarding has compared the lists of a server with its pack."""
    known = _of_this_start()
    if known is not None and known.state(name) is _S.COMPARING:
        known.fire(name, {True: _E.DIFFERS, False: _E.SAME}[differs])


#: Set while arbora itself asks a server, so that the question for the proof gets through.
_ASKING: ContextVar[bool] = ContextVar("arbora_asks_for_the_proof", default=False)


@contextlib.contextmanager
def asks_for_the_proof() -> Iterator[None]:
    """Connections opened here only ask the server about itself."""
    token = _ASKING.set(True)
    try:
        yield
    finally:
        _ASKING.reset(token)


def refuse_unproven(name: str) -> None:
    """Refuse a connection of a call to a server without a proof of this start."""
    from arbora.api.invoke.pipeline import OperationRefused

    if _ASKING.get() or release_state(name) not in UNPROVEN_STATES:
        return
    refuse_silent(name)
    raise OperationRefused(
        "UNAVAILABLE",
        {
            "server": name,
            "reason": "release_is_being_checked",
            "next_step": "Nothing was sent. Arbora checks the release of the connector, "
            "try again in a moment.",
            "retry_after_s": int(PROOF_WAIT_S),
        },
    )
