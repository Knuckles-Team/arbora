"""``SandboxRun``: the local sandbox as an explicit state machine (ARBORA-DEPLOY-R019.6).

Six states, seven events. The table :data:`EDGES` is the only authority: any other
pair raises :class:`SandboxTransitionRefused` with ``SANDBOX_TRANSITION_REFUSED``.
A command applies one event only after the work it names succeeded, and the state is
written once per edge to ``sandbox-run.json`` in the sandbox directory.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

__all__ = [
    "EDGES",
    "INITIAL",
    "RUN_FILE",
    "SandboxEvent",
    "SandboxRun",
    "SandboxState",
    "SandboxTransitionRefused",
    "transition",
]

RUN_FILE = "sandbox-run.json"
REFUSED = "SANDBOX_TRANSITION_REFUSED"


class SandboxState(Enum):
    IDLE = "Idle"
    STARTING = "Starting"
    RUNNING = "Running"
    DRIVING = "Driving"
    STOPPING = "Stopping"
    FAILED = "Failed"


class SandboxEvent(Enum):
    START = "start"
    READY = "ready"
    DRIVE = "drive"
    DRIVE_DONE = "drive_done"
    STOP = "stop"
    STOPPED = "stopped"
    FAIL = "fail"


S, E = SandboxState, SandboxEvent
INITIAL = S.IDLE

#: The twelve legal edges.
EDGES: MappingProxyType[tuple[SandboxState, SandboxEvent], SandboxState] = (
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


class SandboxTransitionRefused(ValueError):
    """An event the state does not accept; the state does not change.

    It is the sandbox's form of the core ``TransitionRefused``.
    """

    code = REFUSED
    machine = "SandboxRun"

    def __init__(self, from_state: SandboxState, event: SandboxEvent) -> None:
        self.from_state = from_state
        self.event = event
        super().__init__(
            f"{REFUSED}: machine={self.machine} from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(state: SandboxState, event: SandboxEvent) -> SandboxState:
    """The one function that decides a sandbox run move."""
    target = EDGES.get((state, event))
    if target is None:
        raise SandboxTransitionRefused(state, event)
    return target


@dataclass
class SandboxRun:
    """One sandbox in a directory; the only writer of ``sandbox-run.json``."""

    directory: Path
    state: SandboxState = INITIAL

    @classmethod
    def resume(cls, directory: Path) -> SandboxRun:
        path = directory / RUN_FILE
        if not path.is_file():
            return cls(directory)
        stored = json.loads(path.read_text(encoding="utf-8"))
        return cls(directory, SandboxState(stored["state"]))

    def apply(self, event: SandboxEvent) -> SandboxState:
        """Take ``event`` and persist the result; an illegal event writes nothing."""
        self.state = transition(self.state, event)
        self._write()
        return self.state

    def _write(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        document: dict[str, Any] = {"state": self.state.value}
        path = self.directory / RUN_FILE
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(document), encoding="utf-8")
        os.replace(temporary, path)
