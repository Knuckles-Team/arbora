"""The eval run is an explicit state machine (ARBORA-FLEET-R094.5).

``passed`` and ``failed`` of the release verdict belong to ``PIPE-GATES-R107.4``,
which reads ``scored``. A run that stops on a typed refusal (``EVAL_ENDPOINT_UNSET``,
``EVAL_TARGET_NOT_ARBORA_CITY``) is ``failed``. ``scored`` and ``failed`` are terminal.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

ILLEGAL_TRANSITION = "ILLEGAL_TRANSITION"
RUN_MACHINE = "eval_run"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SCORED = "scored"
    FAILED = "failed"


class RunEvent(StrEnum):
    START = "start"
    SCORE = "score"
    REFUSE = "refuse"


@dataclass(frozen=True, slots=True)
class RunEdge:
    edge_id: str
    source: RunState
    event: RunEvent
    target: RunState


_S, _E = RunState, RunEvent
RUN_INITIAL = _S.QUEUED
RUN_TERMINALS = frozenset({_S.SCORED, _S.FAILED})
RUN_EDGES: tuple[RunEdge, ...] = (
    RunEdge("R01", _S.QUEUED, _E.START, _S.RUNNING),
    RunEdge("R02", _S.RUNNING, _E.SCORE, _S.SCORED),
    RunEdge("R03", _S.RUNNING, _E.REFUSE, _S.FAILED),
    RunEdge("R04", _S.QUEUED, _E.REFUSE, _S.FAILED),
)
_BY_PAIR = MappingProxyType({(e.source, e.event): e for e in RUN_EDGES})


class IllegalRunTransition(RuntimeError):
    """The machine refused an event (``ILLEGAL_TRANSITION``)."""

    code = ILLEGAL_TRANSITION
    machine = RUN_MACHINE

    def __init__(self, from_state: RunState, event: RunEvent) -> None:
        self.from_state, self.event = from_state, event
        super().__init__(
            f"{ILLEGAL_TRANSITION}: eval run in {from_state.value!r} refuses {event.value!r}"
        )


def transition(state: RunState, event: RunEvent) -> RunState:
    """The one transition function of the eval run machine."""
    edge = _BY_PAIR.get((state, event))
    if edge is None:
        raise IllegalRunTransition(state, event)
    return edge.target
