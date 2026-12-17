"""Use-case runs: admitted with a priority, hops handed to the fan-out.

ARBORA-FLEET-R100: a use-case prompt run is admitted with a priority — its
declared urgency, then its critical-path length — and its hops run through the
run loop's dependency-ordered fan-out (MERISTEM-RUN-R021), so independent hops
run at once and dependent hops wait only for what they need.

The admission is arbora's own (the engine's WorkItem admission, through
``arbora.work_items``); the scheduling is the run loop's and nothing else
(``contracts/usecase-hop-fanout.md``). An unknown question is
``USECASE_UNKNOWN``. While MERISTEM-RUN-R021 is unmerged the fan-out binding
refuses ``UPGRADE_REQUIRED`` (arbora.usecase.fanout), and the run is refused
before admission — no run is reported started that did not start.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.catalogue import UsecaseCatalogue, UsecaseQuestion
from arbora.usecase.fanout import TaskGraphFanout, task_graph_fanout
from arbora.usecase.hop_graph import UsecaseHopGraph, hop_graph_for, run_priority

__all__ = ["UsecaseRunPlan", "start_usecase_run", "usecase_run_plan"]

#: The WorkItem kind of a use-case run.
USECASE_RUN_KIND = "usecase.run"


def _graph_digest(graph: UsecaseHopGraph) -> str:
    canonical = json.dumps(graph.as_task_graph(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class UsecaseRunPlan:
    """What one use-case run admits: the priority and the graph it runs."""

    question_id: str
    priority: int
    graph: UsecaseHopGraph

    @property
    def graph_digest(self) -> str:
        return _graph_digest(self.graph)


def usecase_run_plan(catalogue: UsecaseCatalogue, question_id: str) -> UsecaseRunPlan:
    """Build one question's run plan; an unknown id is ``USECASE_UNKNOWN``."""
    try:
        question = catalogue.question(question_id)
    except KeyError as exc:
        raise OperationRefused(
            "USECASE_UNKNOWN",
            {"question": question_id, "reason": "the catalogue holds no such question"},
        ) from exc
    return _plan_for(question)


def _plan_for(question: UsecaseQuestion) -> UsecaseRunPlan:
    graph = hop_graph_for(question)
    return UsecaseRunPlan(
        question_id=question.id,
        priority=run_priority(question, graph),
        graph=graph,
    )


async def start_usecase_run(
    engine: Any,
    catalogue: UsecaseCatalogue,
    question_id: str,
    *,
    fanout: TaskGraphFanout | None = None,
) -> dict[str, Any]:
    """Admit one use-case run and hand its hop graph to the fan-out.

    Order of operations is the doctrine: resolve the question and build its
    prioritised graph (a cycle or an unknown dependency refuses here), resolve
    the fan-out — the refusal that stands in for MERISTEM-RUN-R021 while it is
    unmerged — admit the WorkItem with the priority, then hand the graph over.
    A refusal at any step means no run was reported started.
    """
    from arbora import work_items

    plan = usecase_run_plan(catalogue, question_id)
    port = task_graph_fanout() if fanout is None else fanout
    item_id, created = work_items.submit_work_item_atomic(
        engine,
        kind=USECASE_RUN_KIND,
        idempotency_key=f"usecase-run:{plan.question_id}:{plan.graph_digest}",
        priority=plan.priority,
        description=f"Use-case run {plan.question_id}",
        metadata={
            "usecase_question": plan.question_id,
            "usecase_graph_digest": plan.graph_digest,
            "usecase_critical_path": list(plan.graph.critical_path),
            "usecase_stages": [list(stage) for stage in plan.graph.stages],
        },
    )
    receipt = await port.submit(plan.graph, run_ref=item_id)
    return {"work_item_id": item_id, "created": created, "fanout": receipt}
