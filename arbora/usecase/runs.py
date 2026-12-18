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
from typing import Any, Protocol

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.catalogue import UsecaseCatalogue
from arbora.usecase.plan import compile_run
from arbora.usecase.step_graph import StepGraph, run_priority, step_graph_for

__all__ = [
    "EDGES",
    "INITIAL",
    "USECASE_RUN_TRANSITION_ILLEGAL",
    "KvRunStore",
    "RunStore",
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
RUN_NAMESPACE = "usecase-run"
#: The memory handlers never read their operation argument.
_NO_OP: Any = None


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

    def acts_done(self, phase: int) -> bool:
        """Every act step of ``phase`` ran under an approved plan reference."""
        held = self.acts.get(phase, {})
        return all(ref for ref in held.values())


def open_run(
    tenant: str, run_id: str, compiled: Mapping[str, Any]
) -> UsecaseRunRecord:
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
    """The record after ``event``: the guards are read from the record itself."""
    state = transition(
        record.state,
        event,
        last_phase=record.phase >= record.phases - 1,
        acts_done=record.acts_done(record.phase),
    )
    moved = record.phase + 1 if event is _E.APPROVAL_GRANTED else record.phase
    return replace(record, state=state, phase=moved)


def admit_phase(record: UsecaseRunRecord, phase: int) -> None:
    """Refuse a phase the run may not take yet.

    A run that was refused or ended takes no phase. A phase above the run's own
    is out of order. A phase k above 0 needs every act step of phase k-1 to have
    run under an approved plan reference.
    """
    if record.state is _S.REFUSED:
        raise OperationRefused(
            USECASE_APPROVAL_DENIED, {"run_id": record.run_id, "phase": phase}
        )
    if record.state in TERMINALS:
        raise UsecaseRunTransitionIllegal(
            record.state, _E.PHASE_DONE, "the run has ended"
        )
    if phase > record.phase:
        raise OperationRefused(
            USECASE_PHASE_OUT_OF_ORDER,
            {"run_id": record.run_id, "phase": phase, "expected": record.phase},
        )
    if phase > 0 and not record.acts_done(phase - 1):
        raise OperationRefused(
            USECASE_APPROVAL_OPEN, {"run_id": record.run_id, "phase": phase}
        )


class RunStore(Protocol):
    """Where run records live: an engine record keyed by tenant and run id."""

    async def get(self, context: Any, run_id: str) -> UsecaseRunRecord | None: ...

    async def put(self, context: Any, record: UsecaseRunRecord) -> None: ...


class KvRunStore:
    """The run record in the caller's memory, under ``usecase-run/<run id>``."""

    async def get(self, context: Any, run_id: str) -> UsecaseRunRecord | None:
        from arbora.api.ops.memory import handle_memory_read

        answer = await handle_memory_read(
            context, {"namespace": RUN_NAMESPACE, "key": run_id}, _NO_OP
        )
        value = answer["value"]
        if not value["found"]:
            return None
        raw = value["value"]
        return UsecaseRunRecord(
            tenant=str(raw["tenant"]),
            run_id=run_id,
            case_id=str(raw["case_id"]),
            phases=int(raw["phases"]),
            state=UsecaseRunState(raw["state"]),
            phase=int(raw["phase"]),
            acts={int(k): dict(v) for k, v in raw.get("acts", {}).items()},
        )

    async def put(self, context: Any, record: UsecaseRunRecord) -> None:
        from arbora.api.ops.memory import handle_memory_write

        await handle_memory_write(
            context,
            {
                "namespace": RUN_NAMESPACE,
                "key": record.run_id,
                "value": {
                    "tenant": record.tenant,
                    "case_id": record.case_id,
                    "phases": record.phases,
                    "state": record.state.value,
                    "phase": record.phase,
                    "acts": {str(k): dict(v) for k, v in record.acts.items()},
                },
            },
            _NO_OP,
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
