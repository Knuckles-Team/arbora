"""The SandboxRun state machine (ARBORA-DEPLOY-R019.6).

A sandbox run is ``idle``, ``starting``, ``running``, ``driving``,
``stopping`` or ``failed``. The edge table below is the only authority; the
commands of :mod:`arbora.deployment.sandbox` apply one event only after the
work it names has succeeded. Any other pair is refused with the typed
``SANDBOX_TRANSITION_REFUSED``, which is a core :class:`TransitionRefused`.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from types import MappingProxyType

from arbora.work_items import TransitionRefused

__all__ = [
    "MACHINE",
    "SANDBOX_RUN_EDGES",
    "SandboxEvent",
    "SandboxState",
    "SandboxTransitionRefused",
    "transition",
]

MACHINE = "SandboxRun"


class SandboxState(enum.Enum):
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    DRIVING = "driving"
    STOPPING = "stopping"
    FAILED = "failed"


class SandboxEvent(enum.Enum):
    START = "start"
    READY = "ready"
    DRIVE = "drive"
    DRIVE_DONE = "drive_done"
    STOP = "stop"
    STOPPED = "stopped"
    FAIL = "fail"


_S, _E = SandboxState, SandboxEvent
#: The 12 legal edges: (state, event) -> state.
SANDBOX_RUN_EDGES: Mapping[tuple[SandboxState, SandboxEvent], SandboxState] = (
    MappingProxyType(
        {
            (_S.IDLE, _E.START): _S.STARTING,
            (_S.STARTING, _E.READY): _S.RUNNING,
            (_S.STARTING, _E.FAIL): _S.FAILED,
            (_S.RUNNING, _E.DRIVE): _S.DRIVING,
            (_S.DRIVING, _E.DRIVE_DONE): _S.RUNNING,
            (_S.RUNNING, _E.FAIL): _S.FAILED,
            (_S.DRIVING, _E.FAIL): _S.FAILED,
            (_S.RUNNING, _E.STOP): _S.STOPPING,
            (_S.DRIVING, _E.STOP): _S.STOPPING,
            (_S.FAILED, _E.STOP): _S.STOPPING,
            (_S.STOPPING, _E.STOPPED): _S.IDLE,
            (_S.STOPPING, _E.FAIL): _S.FAILED,
        }
    )
)


class SandboxTransitionRefused(TransitionRefused):
    """An event the SandboxRun machine refuses from the current state."""

    code = "SANDBOX_TRANSITION_REFUSED"

    def __init__(self, from_state: SandboxState, event: SandboxEvent) -> None:
        super().__init__(MACHINE, from_state.value, event.value, "illegal_edge")


def transition(state: SandboxState, event: SandboxEvent) -> SandboxState:
    """The state after ``event``, or the typed refusal for an illegal pair."""
    try:
        return SANDBOX_RUN_EDGES[(state, event)]
    except KeyError:
        raise SandboxTransitionRefused(state, event) from None
