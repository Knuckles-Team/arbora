"""Explicit machines for the observer producers that own a lifecycle (ARBORA-OPS-R960.4, R960.8).

Each machine is one edge table. A pair the table does not hold raises
:class:`~arbora.work_items.TransitionRefused` (``TRANSITION_REFUSED``); the state does not
change and nothing is emitted. :meth:`apply` is the only writer of ``state`` and emits one
observer event for each edge it takes.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from arbora.observer.emit import ObserverKind, emit

__all__ = [
    "TransitionRefused",
    "RELEASE_GATE_EDGES",
    "REMEDIATION_EDGES",
    "GateEvent",
    "GateState",
    "ReleaseGateMachine",
    "RemediationEvent",
    "RemediationMachine",
    "RemediationState",
    "emit_release_gate",
]


class TransitionRefused(Exception):
    """An event the machine's state does not accept (``TRANSITION_REFUSED``)."""

    code = "TRANSITION_REFUSED"

    def __init__(self, machine: str, from_state: str, event: str, reason: str) -> None:
        super().__init__(f"{machine} refused {event!r} from {from_state!r} ({reason})")
        self.machine = machine
        self.from_state = from_state
        self.event = event
        self.reason = reason


class GateState(StrEnum):
    PENDING = "Pending"
    RUNNING = "Running"
    PASSED = "Passed"
    FAILED = "Failed"
    WAIVED = "Waived"


class GateEvent(StrEnum):
    START = "Start"
    PASS = "Pass"
    FAIL = "Fail"
    WAIVE = "Waive"


_G, _GE = GateState, GateEvent
RELEASE_GATE_EDGES: Mapping[tuple[GateState, GateEvent], GateState] = MappingProxyType(
    {
        (_G.PENDING, _GE.START): _G.RUNNING,
        (_G.RUNNING, _GE.PASS): _G.PASSED,
        (_G.RUNNING, _GE.FAIL): _G.FAILED,
        (_G.PENDING, _GE.WAIVE): _G.WAIVED,
        (_G.RUNNING, _GE.WAIVE): _G.WAIVED,
    }
)


class RemediationState(StrEnum):
    PROPOSED = "Proposed"
    APPROVED = "Approved"
    APPLIED = "Applied"
    REJECTED = "Rejected"
    FAILED = "Failed"


class RemediationEvent(StrEnum):
    APPROVE = "Approve"
    APPLY = "Apply"
    REJECT = "Reject"
    FAIL = "Fail"


_R, _RE = RemediationState, RemediationEvent
REMEDIATION_EDGES: Mapping[
    tuple[RemediationState, RemediationEvent], RemediationState
] = MappingProxyType(
    {
        (_R.PROPOSED, _RE.APPROVE): _R.APPROVED,
        (_R.PROPOSED, _RE.REJECT): _R.REJECTED,
        (_R.APPROVED, _RE.APPLY): _R.APPLIED,
        (_R.APPROVED, _RE.FAIL): _R.FAILED,
    }
)


def _step[S: StrEnum, E: StrEnum](
    machine: str, edges: Mapping[tuple[S, E], S], state: S, event: E
) -> S:
    try:
        return edges[(state, event)]
    except KeyError:
        raise TransitionRefused(
            machine, state.value, event.value, "illegal edge"
        ) from None


class ReleaseGateMachine:
    """One release gate of one target: ``Pending`` until started, then passed, failed or waived."""

    name = "ReleaseGate"

    def __init__(self, gate: str, target: str, subject: str) -> None:
        self.gate = gate
        self.target = target
        self.subject = subject
        self.state = GateState.PENDING

    def apply(self, event: GateEvent) -> GateState:
        """Take the edge, then emit one ``release_gate`` event with the new state."""
        self.state = _step(self.name, RELEASE_GATE_EDGES, self.state, event)
        emit(
            ObserverKind.RELEASE_GATE,
            self.subject,
            self.state.value.lower(),
            attrs={"gate": self.gate, "target": self.target},
        )
        return self.state


def emit_release_gate(
    gate: str, target: str, subject: str, outcome: GateEvent
) -> GateState:
    """Run one finished gate to its end: ``Pass`` or ``Fail`` after ``Start``, or ``Waive``."""
    machine = ReleaseGateMachine(gate, target, subject)
    if outcome is not GateEvent.WAIVE:
        machine.apply(GateEvent.START)
    return machine.apply(outcome)


class RemediationMachine:
    """One remediation of one process run: proposed, then approved and applied, or ended."""

    name = "Remediation"

    def __init__(self, subject: str, state: RemediationState = _R.PROPOSED) -> None:
        self.subject = subject
        self.state = state

    def start(self) -> RemediationState:
        """Record the proposal: emit its ``proposed`` state."""
        self._emit()
        return self.state

    def apply(self, event: RemediationEvent) -> RemediationState:
        """Take the edge, then emit one ``remediation`` event with the new state."""
        self.state = _step(self.name, REMEDIATION_EDGES, self.state, event)
        self._emit()
        return self.state

    def _emit(self) -> None:
        emit(ObserverKind.REMEDIATION, self.subject, self.state.value.lower())
