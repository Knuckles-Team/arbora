"""``ArboraCityRun``: the local arbora-city lifecycle as an explicit state machine (ARBORA-DEPLOY-R019.6).

The edge table :data:`EDGES` is the only authority. A pair it does not hold raises
:class:`ArboraCityTransitionRefused` with the code ``ARBORA_CITY_TRANSITION_REFUSED``, carrying
``machine``, ``from_state`` and ``event``; the state does not change and nothing is written.
:meth:`ArboraCityRun.apply` is the only writer of the run state file, once for each edge.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from arbora.work_items import TransitionRefused

RUN_STATE_FILE = "arbora-city-run.json"
TRANSITION_REFUSED = "ARBORA_CITY_TRANSITION_REFUSED"
MACHINE = "ArboraCityRun"


class ArboraCityState(StrEnum):
    """Where an arbora-city run is in its life."""

    IDLE = "Idle"
    STARTING = "Starting"
    RUNNING = "Running"
    DRIVING = "Driving"
    STOPPING = "Stopping"
    FAILED = "Failed"


class ArboraCityEvent(StrEnum):
    """What happens to an arbora-city run."""

    START = "start"
    READY = "ready"
    DRIVE = "drive"
    DRIVE_DONE = "drive_done"
    STOP = "stop"
    STOPPED = "stopped"
    FAIL = "fail"


S, E = ArboraCityState, ArboraCityEvent

INITIAL = S.IDLE

#: Every legal (state, event) pair and the state it leads to.
EDGES: Mapping[tuple[ArboraCityState, ArboraCityEvent], ArboraCityState] = (
    MappingProxyType(
        {
            (S.IDLE, E.START): S.STARTING,
            (S.STARTING, E.READY): S.RUNNING,
            (S.STARTING, E.FAIL): S.FAILED,
            (S.RUNNING, E.DRIVE): S.DRIVING,
            (S.DRIVING, E.DRIVE_DONE): S.RUNNING,
            (S.RUNNING, E.FAIL): S.FAILED,
            (S.DRIVING, E.FAIL): S.FAILED,
            (S.RUNNING, E.STOP): S.STOPPING,
            (S.DRIVING, E.STOP): S.STOPPING,
            (S.FAILED, E.STOP): S.STOPPING,
            (S.STOPPING, E.STOPPED): S.IDLE,
            (S.STOPPING, E.FAIL): S.FAILED,
        }
    )
)


class ArboraCityTransitionRefused(TransitionRefused):
    """An event the state does not accept; it maps to the core ``TransitionRefused``."""

    code = TRANSITION_REFUSED

    def __init__(self, state: ArboraCityState, event: ArboraCityEvent) -> None:
        super().__init__(MACHINE, state.value, event.value, "illegal edge")
        self.args = (
            f"{TRANSITION_REFUSED}: state {state.value} does not accept event {event.value}",
        )


def transition(state: ArboraCityState, event: ArboraCityEvent) -> ArboraCityState:
    """The state ``event`` leads to from ``state``, or :class:`ArboraCityTransitionRefused`."""
    try:
        return EDGES[(state, event)]
    except KeyError:
        raise ArboraCityTransitionRefused(state, event) from None


class ArboraCityRun:
    """One arbora-city run in a state directory; the only writer of its run state file."""

    def __init__(self, root: Path, state: ArboraCityState = INITIAL) -> None:
        self.root = root
        self.state = state

    @classmethod
    def resume(cls, root: Path) -> ArboraCityRun:
        """The run stored in ``root``, or an ``Idle`` run when none is stored."""
        path = root / RUN_STATE_FILE
        if not path.exists():
            return cls(root)
        return cls(root, ArboraCityState(json.loads(path.read_text())["state"]))

    def apply(self, event: ArboraCityEvent) -> ArboraCityState:
        """Take ``event`` and persist the new state, once for this edge."""
        self.state = transition(self.state, event)
        self._write()
        return self.state

    def _write(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / RUN_STATE_FILE
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"state": self.state.value}))
        os.replace(temporary, path)
