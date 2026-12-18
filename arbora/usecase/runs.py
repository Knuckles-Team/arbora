"""Use-case runs: one case compiled to served plan requests (ARBORA-FLEET-R100).

A run is the ``agents.plan_run`` request of each approval phase of the case
(``arbora.usecase.plan``). The client sends phase 0, and each later phase only
after arbora's own preview-then-confirm gate was answered for the act steps it
holds. Admission, priority, the effect journal and the audit are the served
operation's; this module adds only the priority the case declares, which a
caller passes as the run's priority, and the refusal of an unknown case.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.catalogue import UsecaseCatalogue
from arbora.usecase.plan import compile_run
from arbora.usecase.step_graph import StepGraph, run_priority, step_graph_for

__all__ = [
    "EDGES",
    "INITIAL",
    "USECASE_APPROVAL_DENIED",
    "USECASE_APPROVAL_OPEN",
    "USECASE_APPROVAL_UNBOUND",
    "USECASE_PHASE_OUT_OF_ORDER",
    "USECASE_RUN_TRANSITION_ILLEGAL",
    "UsecaseRunEvent",
    "UsecaseRunRecord",
    "UsecaseRunPlan",
    "UsecaseRunState",
    "UsecaseRunTransitionIllegal",
    "admit_phase",
    "advance",
    "open_run",
    "transition",
    "usecase_run_plan",
]

MACHINE = "UsecaseRun"
USECASE_RUN_TRANSITION_ILLEGAL = "USECASE_RUN_TRANSITION_ILLEGAL"
USECASE_PHASE_OUT_OF_ORDER = "USECASE_PHASE_OUT_OF_ORDER"
USECASE_APPROVAL_OPEN = "USECASE_APPROVAL_OPEN"
USECASE_APPROVAL_DENIED = "USECASE_APPROVAL_DENIED"
USECASE_APPROVAL_UNBOUND = "USECASE_APPROVAL_UNBOUND"


class UsecaseRunState(StrEnum):
    """Where one run of a case is; ``Answered``, ``Refused`` and ``Abandoned`` end it."""

    COMPILED = "Compiled"
    RUNNING = "Running"
    AWAITING_APPROVAL = "AwaitingApproval"
    ANSWERED = "Answered"
    REFUSED = "Refused"
    ABANDONED = "Abandoned"


class UsecaseRunEvent(StrEnum):
    """What happens to a run."""

    START = "start"
    PHASE_DONE = "phase_done"
    APPROVAL_FILED = "approval_filed"
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_DENIED = "approval_denied"
    APPROVAL_EXPIRED = "approval_expired"
    ANSWER = "answer"
    ABANDON = "abandon"


_S, _E = UsecaseRunState, UsecaseRunEvent
INITIAL = _S.COMPILED
TERMINALS = frozenset({_S.ANSWERED, _S.REFUSED, _S.ABANDONED})

#: Every legal (state, event) pair and the state it leads to. ``answer`` is
#: guarded by ``last_phase``, ``approval_granted`` by ``acts_done``.
EDGES: Mapping[tuple[UsecaseRunState, UsecaseRunEvent], UsecaseRunState] = (
    MappingProxyType(
        {
            (_S.COMPILED, _E.START): _S.RUNNING,
            (_S.RUNNING, _E.PHASE_DONE): _S.RUNNING,
            (_S.RUNNING, _E.APPROVAL_FILED): _S.AWAITING_APPROVAL,
            (_S.RUNNING, _E.ANSWER): _S.ANSWERED,
            (_S.AWAITING_APPROVAL, _E.APPROVAL_GRANTED): _S.RUNNING,
            (_S.AWAITING_APPROVAL, _E.APPROVAL_DENIED): _S.REFUSED,
            (_S.AWAITING_APPROVAL, _E.APPROVAL_EXPIRED): _S.REFUSED,
            (_S.COMPILED, _E.ABANDON): _S.ABANDONED,
            (_S.RUNNING, _E.ABANDON): _S.ABANDONED,
            (_S.AWAITING_APPROVAL, _E.ABANDON): _S.ABANDONED,
        }
    )
)


class UsecaseRunTransitionIllegal(OperationRefused):
    """An event the run state does not accept, or whose guard does not hold."""

    def __init__(
        self, state: UsecaseRunState, event: UsecaseRunEvent, reason: str
    ) -> None:
        super().__init__(
            USECASE_RUN_TRANSITION_ILLEGAL,
            {
                "machine": MACHINE,
                "from_state": state.value,
                "event": event.value,
                "reason": reason,
            },
        )


def transition(
    state: UsecaseRunState,
    event: UsecaseRunEvent,
    *,
    last_phase: bool = False,
    acts_done: bool = False,
) -> UsecaseRunState:
    """The one function that decides an edge of the run, guards included."""
    target = EDGES.get((state, event))
    if target is None:
        raise UsecaseRunTransitionIllegal(state, event, "illegal edge")
    if event is _E.ANSWER and not last_phase:
        raise UsecaseRunTransitionIllegal(state, event, "last_phase")
    if event is _E.APPROVAL_GRANTED and not acts_done:
        raise UsecaseRunTransitionIllegal(state, event, "acts_done")
    return target


@dataclass(frozen=True, slots=True)
class UsecaseRunRecord:
    """The data of one run: its state, its phase and the act steps done per phase."""

    tenant: str
    run_id: str
    case_id: str
    phases: int
    state: UsecaseRunState = INITIAL
    phase: int = 0
    #: Phase number to the act steps it holds and the plan reference each ran under.
    acts: Mapping[int, Mapping[str, str | None]] = field(default_factory=dict)
    #: The stored entry's revision: a write holds only while it is still this.
    revision: int = 0

    def acts_done(self, phase: int) -> bool:
        """Every act step of ``phase`` ran under an approved plan reference."""
        held = self.acts.get(phase, {})
        return all(ref for ref in held.values())


def open_run(tenant: str, run_id: str, compiled: Mapping[str, Any]) -> UsecaseRunRecord:
    """A ``Compiled`` record for a run of one compiled case: its act steps are all open."""
    phases = compiled["phases"]
    return UsecaseRunRecord(
        tenant=tenant,
        run_id=run_id,
        case_id=str(compiled["case"]),
        phases=len(phases),
        acts={
            n: {str(a["step"]): None for a in phase["approvals"]}
            for n, phase in enumerate(phases)
        },
    )


def advance(record: UsecaseRunRecord, event: UsecaseRunEvent) -> UsecaseRunRecord:
    """The record after ``event``: the guards are read from the record itself.

    ``phase`` is the phase that may run now (``Running``) or the phase last run
    (``AwaitingApproval``, waiting for the act steps of the next one). A phase
    done with no act step after it, and a granted approval, move it on by one.
    """
    state = transition(
        record.state,
        event,
        last_phase=record.phase >= record.phases - 1,
        acts_done=record.acts_done(record.phase + 1),
    )
    moves = event in (_E.PHASE_DONE, _E.APPROVAL_GRANTED)
    return replace(
        record, state=state, phase=record.phase + 1 if moves else record.phase
    )


def admit_phase(record: UsecaseRunRecord, phase: int) -> None:
    """Refuse a phase the run may not take now.

    A refused run and an ended run take no phase. A ``Running`` run takes the
    phase it is at (a retry included); a run ``AwaitingApproval`` takes the next
    phase only once every act step that phase holds ran under an approved plan
    reference. Anything else is out of order.
    """
    if record.state is _S.REFUSED:
        raise OperationRefused(
            USECASE_APPROVAL_DENIED, {"run_id": record.run_id, "phase": phase}
        )
    if record.state in TERMINALS:
        raise UsecaseRunTransitionIllegal(
            record.state, _E.PHASE_DONE, "the run has ended"
        )
    expected = (
        record.phase + 1 if record.state is _S.AWAITING_APPROVAL else record.phase
    )
    if phase != expected:
        raise OperationRefused(
            USECASE_PHASE_OUT_OF_ORDER,
            {"run_id": record.run_id, "phase": phase, "expected": expected},
        )
    if record.state is _S.AWAITING_APPROVAL and not record.acts_done(phase):
        raise OperationRefused(
            USECASE_APPROVAL_OPEN, {"run_id": record.run_id, "phase": phase}
        )


@dataclass(frozen=True, slots=True)
class UsecaseRunPlan:
    """What one case's run holds: priority, graph and the compiled phases."""

    case_id: str
    priority: int
    graph: StepGraph
    compiled: dict[str, Any]


def usecase_run_plan(catalogue: UsecaseCatalogue, case_id: str) -> UsecaseRunPlan:
    """Build one case's run plan; an unknown id is ``USECASE_UNKNOWN``."""
    try:
        case = catalogue.case(case_id)
    except KeyError as exc:
        raise OperationRefused(
            "USECASE_UNKNOWN",
            {"case": case_id, "reason": "the catalogue holds no such use case"},
        ) from exc
    graph = step_graph_for(case)
    return UsecaseRunPlan(case_id, run_priority(case, graph), graph, compile_run(case))
