"""Use-case runs: one case compiled to served plan requests (ARBORA-FLEET-R100).

A run is the ``agents.plan_run`` request of each approval phase of the case
(``arbora.usecase.plan``). The client sends phase 0, and each later phase only
after arbora's own preview-then-confirm gate was answered for the act steps it
holds. Admission, priority, the effect journal and the audit are the served
operation's; this module adds only the priority the case declares, which a
caller passes as the run's priority, and the refusal of an unknown case.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.catalogue import UsecaseCatalogue
from arbora.usecase.plan import compile_run
from arbora.usecase.step_graph import StepGraph, run_priority, step_graph_for

__all__ = ["UsecaseRunPlan", "usecase_run_plan"]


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
