"""The start of arbora as one state machine (ARBORA-HOST-R051.1).

What arbora serves follows from the state alone (:data:`SERVES`). The engine answers
first. The records of the servers are read beside the rest of the start, so arbora may
serve before or after that; no server is contacted before both have happened. The start
is complete when every configured server was asked once and arbora's own components are
published.
"""

from __future__ import annotations

import gc
import threading
from collections.abc import Callable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.observability.boot_phases import boot_mark

__all__ = [
    "HEALTH_PROBE",
    "INITIAL",
    "SERVES",
    "START_EDGES",
    "TERMINALS",
    "ArboraStart",
    "StartEvent",
    "StartState",
    "StartTransitionRefused",
    "transition",
]

HEALTH_PROBE = "arbora_start"


class StartState(StrEnum):
    COMPOSING = "composing"
    ENGINE_READY = "engine_ready"
    RECORDS_READ = "records_read"
    SERVING_WITHOUT_RECORDS = "serving_without_records"
    SERVING = "serving"
    FLEET_ASKED = "fleet_asked"
    COMPLETE = "complete"
    STOPPING = "stopping"


class StartEvent(StrEnum):
    ENGINE_ANSWERED = "engine_answered"
    READ_RECORDS = "read_records"
    SERVE = "serve"
    ASKED_FLEET = "asked_fleet"
    PUBLISHED = "published"
    STOP = "stop"


_S, _E = StartState, StartEvent

INITIAL = _S.COMPOSING
TERMINALS = (_S.STOPPING,)

#: Every legal move. The third part is the guard ``published``: whether arbora's own
#: components are there when the last server was asked. ``None`` means no guard.
START_EDGES: Mapping[tuple[StartState, StartEvent, bool | None], StartState] = (
    MappingProxyType(
        {
            (_S.COMPOSING, _E.ENGINE_ANSWERED, None): _S.ENGINE_READY,
            (_S.ENGINE_READY, _E.READ_RECORDS, None): _S.RECORDS_READ,
            (_S.ENGINE_READY, _E.SERVE, None): _S.SERVING_WITHOUT_RECORDS,
            (_S.RECORDS_READ, _E.SERVE, None): _S.SERVING,
            (_S.SERVING_WITHOUT_RECORDS, _E.READ_RECORDS, None): _S.SERVING,
            (_S.SERVING, _E.ASKED_FLEET, False): _S.FLEET_ASKED,
            (_S.SERVING, _E.ASKED_FLEET, True): _S.COMPLETE,
            (_S.FLEET_ASKED, _E.PUBLISHED, None): _S.COMPLETE,
            # The publications run beside the start and may be ready before all of it.
            (_S.ENGINE_READY, _E.PUBLISHED, None): _S.ENGINE_READY,
            (_S.RECORDS_READ, _E.PUBLISHED, None): _S.RECORDS_READ,
            (_S.SERVING_WITHOUT_RECORDS, _E.PUBLISHED, None): (
                _S.SERVING_WITHOUT_RECORDS
            ),
            (_S.SERVING, _E.PUBLISHED, None): _S.SERVING,
            (_S.COMPOSING, _E.STOP, None): _S.STOPPING,
            (_S.ENGINE_READY, _E.STOP, None): _S.STOPPING,
            (_S.RECORDS_READ, _E.STOP, None): _S.STOPPING,
            (_S.SERVING_WITHOUT_RECORDS, _E.STOP, None): _S.STOPPING,
            (_S.SERVING, _E.STOP, None): _S.STOPPING,
            (_S.FLEET_ASKED, _E.STOP, None): _S.STOPPING,
            (_S.COMPLETE, _E.STOP, None): _S.STOPPING,
        }
    )
)

_CATALOG = ("engine_operations", "fleet_of_the_last_start")
#: What people and agents can use in each state.
SERVES: Mapping[StartState, tuple[str, ...]] = MappingProxyType(
    {
        _S.COMPOSING: (),
        _S.ENGINE_READY: (),
        _S.RECORDS_READ: (),
        _S.SERVING_WITHOUT_RECORDS: _CATALOG,
        _S.SERVING: (*_CATALOG, "servers_that_answered"),
        _S.FLEET_ASKED: (*_CATALOG, "servers_that_answered"),
        _S.COMPLETE: (*_CATALOG, "servers_that_answered", "shipped_agents"),
        _S.STOPPING: (),
    }
)


class StartTransitionRefused(RuntimeError):
    """An event that the state of the start does not accept; nothing changes."""

    code = "START_TRANSITION_ILLEGAL"
    machine = "arbora_start"

    def __init__(self, from_state: StartState, event: StartEvent) -> None:
        self.from_state = from_state
        self.event = event
        super().__init__(
            f"{self.code}: machine={self.machine} from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(
    current: StartState, event: StartEvent, *, published: bool = False
) -> StartState:
    """The one function that decides a move of the start."""
    target = START_EDGES.get((current, event, None))
    if target is None:
        target = START_EDGES.get((current, event, published))
    if target is None:
        raise StartTransitionRefused(current, event)
    return target


def _entered(state: StartState) -> None:
    """Mark the time of a state; at the end of the start, keep what the start built.

    What is built then lives as long as the process (ARBORA-HOST-R053.3).

    A full collection stops every thread for as long as it searches. After this it
    searches only what the work since the start has left.
    """
    boot_mark(f"start_{state.value}")
    if state is _S.COMPLETE:
        gc.freeze()


class ArboraStart:
    """The state of one process; :meth:`fire` is its only writer. Safe on any thread."""

    def __init__(self, published: Callable[[], bool] = lambda: True) -> None:
        self._state = INITIAL
        self._changed = threading.Condition(threading.RLock())
        #: Whether arbora's own components are all there; a host without any says yes.
        self.published = published

    @property
    def state(self) -> StartState:
        return self._state

    def fire(self, event: StartEvent) -> StartState:
        with self._changed:
            # The guard is read here: a publication that ends now fires its own event.
            before = self._state
            self._state = transition(before, event, published=self.published())
            self._changed.notify_all()
        if self._state is not before:
            _entered(self._state)
        return self._state

    def tell(self, event: StartEvent) -> bool:
        """Fire from a thread that can outlive the start; ``False`` once it has stopped."""
        with self._changed:
            if self._state in TERMINALS:
                return False
            self.fire(event)
            return True

    def tell_published(self) -> None:
        """The publications have ended; it counts only when all of them are there."""
        if self.published():
            self.tell(_E.PUBLISHED)

    def bind(self, probes: Any) -> ArboraStart:
        """Show this start in the health report."""
        probes.bind(HEALTH_PROBE, self.probe)
        return self

    def stop(self) -> None:
        """End the start from any state; a second stop changes nothing."""
        with self._changed:
            if self._state not in TERMINALS:
                self._state = transition(self._state, _E.STOP)
                self._changed.notify_all()

    def wait_until_fleet_may_be_asked(self) -> bool:
        """Wait for the records and for serving; ``False`` when arbora stops before."""
        with self._changed:
            self._changed.wait_for(lambda: self._state in (_S.SERVING, _S.STOPPING))
            return self._state is _S.SERVING

    def probe(self, _session: object = None) -> dict[str, object]:
        """For the health report: the state and what it serves. It never gates."""
        state = self._state
        detail = {"state": state.value, "serves": list(SERVES[state])}
        return {"name": HEALTH_PROBE, "status": "ok", "detail": detail}
