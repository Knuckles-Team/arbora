"""Which imported connectors the catalog shows, and why one is missing (ARBORA-FLEET-R041.17.11).

The engine shows the components of a pack some time after its import, when it has
projected the pack. A read of the catalog before that lacks the connector and says nothing
about the reason. So only a read that held a connector counts for it. For the others the
engine is asked how far the pack is, until it shows the pack, refuses it, or the time is
over. Nothing of this is stored: the next start asks the engine again.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.fleet.pack_projection import SCHEMA_TOO_LARGE, projection_of

__all__ = [
    "INITIAL",
    "SHOW_EDGES",
    "SHOW_WAIT_S",
    "TERMINALS",
    "PackShowing",
    "ShowEvent",
    "ShowState",
    "ShowTransitionRefused",
    "event_of",
    "transition",
]

#: How long the pass waits for the engine to show one imported connector.
SHOW_WAIT_S = 120.0


class ShowState(StrEnum):
    #: The engine has the pack and does not show its components yet.
    PROJECTING = "projecting"
    #: A read of the catalog can hold it now.
    READABLE = "readable"
    SERVED = "served"
    #: The engine could not project the pack.
    FAILED = "projection_failed"
    #: It was not shown in time; the next pass looks again.
    LATE = "not_shown_in_time"


class ShowEvent(StrEnum):
    SHOWN = "shown"
    READ_HOLDS = "read_holds"
    READ_LACKS = "read_lacks"
    #: The catalog could not be read, and the pass does not try again.
    READ_REFUSED = "read_refused"
    REFUSED = "refused"
    TIME_OVER = "time_over"
    #: The pass imported another pack of a connector that was listed from its record.
    REPLACED = "replaced"


_S, _E = ShowState, ShowEvent
#: An unchanged pack is read at once, a new one when the engine has projected it.
INITIAL = (_S.READABLE, _S.PROJECTING)
#: The states in which a pass looks no further; only another pack opens them again.
TERMINALS = (_S.SERVED, _S.FAILED, _S.LATE)
SHOW_EDGES: Mapping[tuple[ShowState, ShowEvent], ShowState] = MappingProxyType(
    {
        (_S.PROJECTING, _E.SHOWN): _S.READABLE,
        (_S.PROJECTING, _E.REFUSED): _S.FAILED,
        (_S.PROJECTING, _E.TIME_OVER): _S.LATE,
        (_S.READABLE, _E.READ_HOLDS): _S.SERVED,
        (_S.READABLE, _E.READ_LACKS): _S.PROJECTING,
        (_S.READABLE, _E.READ_REFUSED): _S.LATE,
        (_S.READABLE, _E.REPLACED): _S.PROJECTING,
        (_S.PROJECTING, _E.REPLACED): _S.PROJECTING,
        (_S.SERVED, _E.REPLACED): _S.PROJECTING,
        (_S.FAILED, _E.REPLACED): _S.PROJECTING,
        (_S.LATE, _E.REPLACED): _S.PROJECTING,
    }
)


class ShowTransitionRefused(RuntimeError):
    """An event that the state of the connector does not accept; nothing changes."""

    code = "SHOW_TRANSITION_ILLEGAL"

    def __init__(self, from_state: ShowState, event: ShowEvent) -> None:
        self.from_state, self.event = from_state, event
        super().__init__(
            f"{self.code}: machine=pack_showing from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(state: ShowState, event: ShowEvent) -> ShowState:
    """The state after ``event``.

    Raises:
        ShowTransitionRefused: The state does not accept the event.
    """
    after = SHOW_EDGES.get((state, event))
    if after is None:
        raise ShowTransitionRefused(state, event)
    return after


def event_of(status: Any) -> ShowEvent | None:
    """What the engine's row of a pack says; ``None``: it is not through yet."""
    if getattr(status, "head", None) is None:
        return None
    found = projection_of(status)
    if found.state == "failed" and found.code not in SCHEMA_TOO_LARGE:
        return ShowEvent.REFUSED
    waits = found.state == "pending" or getattr(status, "catalog", "") == "waiting"
    return None if waits else ShowEvent.SHOWN


@dataclass(slots=True)
class PackShowing:
    """The connectors of one pass."""

    wait_s: float = SHOW_WAIT_S
    clock: Callable[[], float] = time.monotonic
    _states: dict[str, ShowState] = field(default_factory=dict)
    _since: dict[str, float] = field(default_factory=dict)
    #: The connectors that a read of the catalog did not hold.
    _lacked: set[str] = field(default_factory=set)

    def imported(self, names: Iterable[str], changed: Collection[str]) -> None:
        """The engine holds the packs of these connectors, ``changed`` ones a new one."""
        for name in set(names) - self._states.keys():
            self._states[name] = INITIAL[name in changed]
            self._since[name] = self.clock()

    def replaced(self, names: Iterable[str]) -> None:
        """The pass has just imported another pack of these; those listed before start anew."""
        for name in self._states.keys() & set(names):
            self._lacked.discard(name)
            self._since[name] = self.clock()
            self._send(name, _E.REPLACED)

    def among(self, *states: ShowState) -> set[str]:
        return {name for name, state in self._states.items() if state in states}

    def state(self, name: str) -> ShowState:
        return self._states[name]

    def give_up(self, names: Iterable[str]) -> None:
        """No read of the catalog succeeded for these, and no other one follows."""
        for name in names:
            self._send(name, _E.READ_REFUSED)

    def read(self, covered: Iterable[str], held: Collection[str]) -> None:
        """One read of the catalog for ``covered`` is over; it held ``held``."""
        lacked = set(covered) - set(held)
        self._lacked |= lacked
        for name in covered:
            self._send(name, _E.READ_LACKS if name in lacked else _E.READ_HOLDS)

    def look(self, rows: Mapping[str, Any] | None) -> set[str]:
        """The engine answered ``rows``; return the connectors whose wait has ended badly.

        ``None`` says that it could not answer; then only a read of the catalog can tell.
        """
        waiting = self.among(_S.PROJECTING)
        for name in waiting:
            said = _E.SHOWN if rows is None else event_of(rows.get(name))
            event = self._in_time(name, said)
            if event is not None:
                self._send(name, event)
        return waiting & self.among(_S.FAILED, _S.LATE)

    def waited_s(self) -> float:
        """How long the connector that waits longest has waited."""
        since = [self._since[name] for name in self.among(_S.PROJECTING)]
        return self.clock() - min(since, default=self.clock())

    def _in_time(self, name: str, said: ShowEvent | None) -> ShowEvent | None:
        """``said``, or the end of the wait: a pack is also late when no read holds it."""
        vain = said is None or (said is _E.SHOWN and name in self._lacked)
        over = self.clock() - self._since[name] >= self.wait_s
        return _E.TIME_OVER if vain and over else said

    def _send(self, name: str, event: ShowEvent) -> None:
        self._states[name] = transition(self._states[name], event)
