"""List-changed delivery as one explicit machine per session and surface (ARBORA-FLEET-R102.1).

This module tracks only notifications owed to currently served sessions. Fleet
identity, catalog generations and reconciliation receipts belong to medulla's
RegisterServer, ConnectorPack and AgentComponent contracts and must never be
reconstructed here.

Each (session, surface) pair is the machine ``ChangeDelivery`` with the closed
states ``Idle``, ``Owed`` and ``Failed``. :data:`EDGES` is the only authority,
:func:`transition` is the one function that decides an edge, and the state with
its generation is the data a :class:`ListChangeLedger` holds. A pair the table
does not hold raises :class:`ChangeDeliveryTransitionIllegal`. The ledger never
raises into the request path: a caller that cannot send records ``send_failed``
and the next request of the session retries the notice.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from arbora.work_items import TransitionRefused

logger = logging.getLogger(__name__)

MACHINE = "ChangeDelivery"
CHANGE_DELIVERY_TRANSITION_ILLEGAL = "CHANGE_DELIVERY_TRANSITION_ILLEGAL"


class ChangeSurface(StrEnum):
    """The list a change is announced on."""

    TOOLS = "tools"
    PROMPTS = "prompts"
    RESOURCES = "resources"


class ChangeDeliveryState(StrEnum):
    """Whether a session still owes or was owed a list-changed notice."""

    IDLE = "Idle"
    OWED = "Owed"
    FAILED = "Failed"


class ChangeDeliveryEvent(StrEnum):
    """What happens to one session's notice."""

    CHANGED = "changed"
    DELIVERED = "delivered"
    SEND_FAILED = "send_failed"
    SESSION_REQUESTED = "session_requested"
    SESSION_CLOSED = "session_closed"


S, E = ChangeDeliveryState, ChangeDeliveryEvent

INITIAL = S.IDLE

#: Every legal (state, event) pair and the state it leads to. ``delivered`` is
#: guarded: it applies only when the acknowledged generation is the owed one.
EDGES: Mapping[tuple[ChangeDeliveryState, ChangeDeliveryEvent], ChangeDeliveryState] = (
    MappingProxyType(
        {
            (S.IDLE, E.CHANGED): S.OWED,
            (S.OWED, E.CHANGED): S.OWED,
            (S.OWED, E.DELIVERED): S.IDLE,
            (S.OWED, E.SEND_FAILED): S.FAILED,
            (S.FAILED, E.SESSION_REQUESTED): S.OWED,
            (S.FAILED, E.CHANGED): S.OWED,
            (S.IDLE, E.SESSION_CLOSED): S.IDLE,
            (S.OWED, E.SESSION_CLOSED): S.IDLE,
            (S.FAILED, E.SESSION_CLOSED): S.IDLE,
        }
    )
)


class ChangeDeliveryTransitionIllegal(TransitionRefused):
    """An event the delivery state does not accept; nothing changes."""

    code = CHANGE_DELIVERY_TRANSITION_ILLEGAL

    def __init__(self, state: ChangeDeliveryState, event: ChangeDeliveryEvent) -> None:
        super().__init__(MACHINE, state.value, event.value, "illegal edge")
        self.args = (
            f"{CHANGE_DELIVERY_TRANSITION_ILLEGAL}: state {state.value} "
            f"does not accept event {event.value}",
        )


def transition(
    state: ChangeDeliveryState, event: ChangeDeliveryEvent
) -> ChangeDeliveryState:
    """The state ``event`` leads to from ``state``, or :class:`ChangeDeliveryTransitionIllegal`."""
    try:
        return EDGES[(state, event)]
    except KeyError:
        raise ChangeDeliveryTransitionIllegal(state, event) from None


@dataclass(slots=True)
class _Delivery:
    """The data of one (session, surface) machine."""

    state: ChangeDeliveryState = INITIAL
    generation: int = 0
    #: Whether a send of the owed generation was made; the client has not yet acknowledged it.
    sent: bool = False


class ListChangeLedger:
    """Bounded per-session, per-surface list-change delivery state."""

    def __init__(self) -> None:
        self._generation = 0
        self._entries: dict[tuple[str, ChangeSurface], _Delivery] = {}

    def _entry(self, session_id: str, surface: ChangeSurface) -> _Delivery:
        return self._entries.setdefault((session_id, surface), _Delivery())

    def _fire(self, entry: _Delivery, event: ChangeDeliveryEvent) -> None:
        entry.state = transition(entry.state, event)

    def changed(
        self,
        session_ids: Iterable[str],
        surface: ChangeSurface = ChangeSurface.TOOLS,
    ) -> None:
        """Owe each session a notice for one new revision of ``surface``."""
        sessions = list(session_ids)
        if not sessions:
            return
        self._generation += 1
        for session_id in sessions:
            entry = self._entry(session_id, surface)
            self._fire(entry, E.CHANGED)
            entry.generation = self._generation
            entry.sent = False

    def owed_generation(
        self, session_id: str, surface: ChangeSurface = ChangeSurface.TOOLS
    ) -> int | None:
        """The revision the session is owed, or ``None`` when nothing is owed."""
        entry = self._entries.get((session_id, surface))
        if entry is None or entry.state is S.IDLE:
            return None
        return entry.generation

    def state(
        self, session_id: str, surface: ChangeSurface = ChangeSurface.TOOLS
    ) -> ChangeDeliveryState:
        entry = self._entries.get((session_id, surface))
        return INITIAL if entry is None else entry.state

    def was_sent(
        self, session_id: str, surface: ChangeSurface = ChangeSurface.TOOLS
    ) -> bool:
        entry = self._entries.get((session_id, surface))
        return entry is not None and entry.sent

    def mark_sent(
        self, session_id: str, surface: ChangeSurface = ChangeSurface.TOOLS
    ) -> None:
        """Record that the owed revision was sent; the client has not yet confirmed it."""
        entry = self._entries.get((session_id, surface))
        if entry is not None and entry.state is S.OWED:
            entry.sent = True

    def delivered(
        self,
        session_id: str,
        generation: int,
        surface: ChangeSurface = ChangeSurface.TOOLS,
    ) -> None:
        """Clear the notice when ``generation`` is the owed one; a newer revision stays owed."""
        entry = self._entries.get((session_id, surface))
        if entry is None or entry.state is not S.OWED:
            return
        if entry.generation == generation:
            self._fire(entry, E.DELIVERED)
            entry.sent = False

    def send_failed(
        self, session_id: str, surface: ChangeSurface = ChangeSurface.TOOLS
    ) -> None:
        """Record a send that did not go out; the next request retries it."""
        entry = self._entries.get((session_id, surface))
        if entry is not None and entry.state is S.OWED:
            self._fire(entry, E.SEND_FAILED)
            entry.sent = False

    def session_requested(self, session_id: str) -> None:
        """A session made a request: each failed notice it owes is owed again."""
        for (owner, _surface), entry in self._entries.items():
            if owner == session_id and entry.state is S.FAILED:
                self._fire(entry, E.SESSION_REQUESTED)

    def session_closed(self, session_id: str) -> None:
        for (owner, _surface), entry in self._entries.items():
            if owner == session_id:
                self._fire(entry, E.SESSION_CLOSED)
                entry.sent = False

    def has_pending(self, session_id: str) -> bool:
        """Whether any surface of the session still owes or failed a notice."""
        return any(
            owner == session_id and entry.state is not S.IDLE
            for (owner, _surface), entry in self._entries.items()
        )

    def clear(self) -> None:
        self._entries.clear()


#: The owner of the notices a server publishes to every listening client.
DOOR = "door"


async def publish(
    ledger: ListChangeLedger,
    surface: ChangeSurface,
    send: Callable[[], Awaitable[object]],
    owner: str = DOOR,
) -> bool:
    """Send the owed notice of ``surface`` once and record how it went.

    A failed notice is retried by the next call, so a missed notice is never
    lost. Nothing raises into the caller.
    """
    ledger.session_requested(owner)
    generation = ledger.owed_generation(owner, surface)
    if generation is None:
        return True
    try:
        await send()
    except Exception as exc:
        logger.warning(
            "%s list-changed publish failed: %s",
            surface.value,
            type(exc).__name__,
            exc_info=True,
        )
        ledger.send_failed(owner, surface)
        return False
    ledger.delivered(owner, generation, surface)
    return True
