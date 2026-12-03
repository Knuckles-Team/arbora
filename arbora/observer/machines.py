"""Explicit state machines of the observer producers (ARBORA-OPS-R960.4, R960.8).

Each machine names its states, its events and its legal edges; any other
state and event pair refuses ``TRANSITION_REFUSED``. A machine holds no flag.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from types import MappingProxyType
from typing import ClassVar


class TransitionRefused(Exception):
    """An event the machine does not accept in its current state."""

    code = "TRANSITION_REFUSED"

    def __init__(self, machine: str, state: enum.Enum, event: enum.Enum) -> None:
        self.machine = machine
        self.state = state
        self.event = event
        super().__init__(
            f"{self.code}: {machine} refused {event.value!r} from {state.value!r}"
        )


class TransitionMachine[S: enum.Enum, E: enum.Enum]:
    """One state moved only along a fixed edge table."""

    name: ClassVar[str]
    edges: ClassVar[Mapping]  # (state, event) -> state

    def __init__(self, state: S) -> None:
        self.state = state

    def apply(self, event: E) -> S:
        try:
            self.state = self.edges[(self.state, event)]
        except KeyError:
            raise TransitionRefused(self.name, self.state, event) from None
        return self.state


class GateState(enum.Enum):
    PENDING = "Pending"
    RUNNING = "Running"
    PASSED = "Passed"
    FAILED = "Failed"
    WAIVED = "Waived"


class GateEvent(enum.Enum):
    START = "Start"
    GATE_PASSED = "Pass"
    FAIL = "Fail"
    WAIVE = "Waive"


_G, _GE = GateState, GateEvent


class ReleaseGateMachine(TransitionMachine[GateState, GateEvent]):
    """A release gate: pending, running, then passed, failed or waived."""

    name = "ReleaseGateMachine"
    edges = MappingProxyType(
        {
            (_G.PENDING, _GE.START): _G.RUNNING,
            (_G.RUNNING, _GE.GATE_PASSED): _G.PASSED,
            (_G.RUNNING, _GE.FAIL): _G.FAILED,
            (_G.PENDING, _GE.WAIVE): _G.WAIVED,
            (_G.RUNNING, _GE.WAIVE): _G.WAIVED,
        }
    )

    def __init__(self, state: GateState = GateState.PENDING) -> None:
        super().__init__(state)


class RemediationState(enum.Enum):
    PROPOSED = "Proposed"
    APPROVED = "Approved"
    APPLIED = "Applied"
    REJECTED = "Rejected"
    FAILED = "Failed"


class RemediationEvent(enum.Enum):
    APPROVE = "Approve"
    APPLY = "Apply"
    REJECT = "Reject"
    FAIL = "Fail"


_R, _RE = RemediationState, RemediationEvent


class RemediationMachine(TransitionMachine[RemediationState, RemediationEvent]):
    """A process remediation: proposed, approved, then applied or failed."""

    name = "RemediationMachine"
    edges = MappingProxyType(
        {
            (_R.PROPOSED, _RE.APPROVE): _R.APPROVED,
            (_R.PROPOSED, _RE.REJECT): _R.REJECTED,
            (_R.APPROVED, _RE.APPLY): _R.APPLIED,
            (_R.APPROVED, _RE.FAIL): _R.FAILED,
        }
    )

    def __init__(self, state: RemediationState = RemediationState.PROPOSED) -> None:
        super().__init__(state)


__all__ = [
    "GateEvent",
    "GateState",
    "ReleaseGateMachine",
    "RemediationEvent",
    "RemediationMachine",
    "RemediationState",
    "TransitionMachine",
    "TransitionRefused",
]
