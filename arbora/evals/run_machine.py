"""The eval run is an explicit state machine (ARBORA-FLEET-R094.5).

Run states are ``queued``, ``running``, ``scored`` and ``failed``. ``passed`` and
``failed`` as a release verdict belong to ``PIPE-GATES-R107.4``, which reads
``scored``. ``scored`` and ``failed`` are terminal. An illegal edge raises the
typed ``ILLEGAL_TRANSITION``.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from types import MappingProxyType

__all__ = [
    "RUN_EDGES",
    "IllegalRunTransition",
    "RunEvent",
    "RunState",
    "transition",
]


class RunState(enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SCORED = "scored"
    FAILED = "failed"


class RunEvent(enum.Enum):
    START = "start"
    SCORE = "score"
    FAIL = "fail"


_S, _E = RunState, RunEvent
#: The four legal edges.
RUN_EDGES: Mapping[tuple[RunState, RunEvent], RunState] = MappingProxyType(
    {
        (_S.QUEUED, _E.START): _S.RUNNING,
        (_S.RUNNING, _E.SCORE): _S.SCORED,
        (_S.RUNNING, _E.FAIL): _S.FAILED,
        (_S.QUEUED, _E.FAIL): _S.FAILED,
    }
)


class IllegalRunTransition(Exception):
    """An event the run machine refuses; the run state does not change."""

    code = "ILLEGAL_TRANSITION"
    machine = "eval_run"

    def __init__(self, from_state: RunState, event: RunEvent) -> None:
        self.from_state = from_state
        self.event = event
        super().__init__(
            f"{self.code}: machine={self.machine} from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(current: RunState, event: RunEvent) -> RunState:
    """The one function that decides an eval run move."""
    target = RUN_EDGES.get((current, event))
    if target is None:
        raise IllegalRunTransition(current, event)
    return target
