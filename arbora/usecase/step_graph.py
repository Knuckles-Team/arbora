"""One case's steps as a dependency-ordered graph (ARBORA-FLEET-R100).

A case chains its steps as a graph, not a line: each step declares the steps it
waits for (``after``), steps with no ordering between them are parallel, and the
case carries its parallel stages and its critical path.
This module turns one validated case into that graph and refuses a broken one
with the run loop's own codes before any step runs: ``TASK_GRAPH_CYCLE`` and
``TASK_GRAPH_DEPENDENCY_UNKNOWN``.

Input steps are asked of the person before the run; they are not nodes of the
graph and a step that waits for one waits for nothing in the run.

The graph is not a scheduler. A run follows it as the graph of its agents
(``arbora.usecase.run_graphs``), and the harness starts each step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.catalogue import UsecaseCase

__all__ = ["StepGraph", "step_graph_for"]


@dataclass(frozen=True, slots=True)
class StepGraph:
    """One case's runnable steps (inputs excluded) as a dependency graph.

    ``stages`` is the topological layering (stage 1 first, every step of a stage
    may run at once).
    """

    case_id: str
    nodes: tuple[str, ...]
    after: dict[str, tuple[str, ...]]
    stages: tuple[tuple[str, ...], ...]
    critical_path: tuple[str, ...]

    @property
    def critical_path_length(self) -> int:
        return len(self.critical_path)

    @property
    def width(self) -> int:
        """The most steps that may run at once."""
        return max((len(stage) for stage in self.stages), default=1)

    def as_task_graph(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "nodes": [{"id": n, "after": list(self.after[n])} for n in self.nodes],
            "stages": [list(stage) for stage in self.stages],
            "critical_path": list(self.critical_path),
        }


def _cycle(case_id: str, members: tuple[str, ...]) -> OperationRefused:
    return OperationRefused(
        "TASK_GRAPH_CYCLE",
        {"case": case_id, "cycle": list(members), "reason": "a step waits for itself"},
    )


def _unknown_dependency(case_id: str, step_id: str, dep: str) -> OperationRefused:
    return OperationRefused(
        "TASK_GRAPH_DEPENDENCY_UNKNOWN",
        {
            "case": case_id,
            "step": step_id,
            "after": dep,
            "reason": "the step this entry names is not in the case",
        },
    )


def _check_dependencies(case: UsecaseCase) -> None:
    ids = {step.id for step in case.steps}
    for step in case.steps:
        unknown = [dep for dep in step.after if dep not in ids]
        if unknown:
            raise _unknown_dependency(case.id, step.id, unknown[0])


def _runnable_after(case: UsecaseCase) -> dict[str, tuple[str, ...]]:
    """Each runnable step's dependencies; an input step is not a node."""
    _check_dependencies(case)
    inputs = {step.id for step in case.steps if step.kind == "input"}
    runnable = [step for step in case.steps if step.kind != "input"]
    return {s.id: tuple(dict.fromkeys(set_minus(s.after, inputs))) for s in runnable}


def set_minus(items: tuple[str, ...], drop: set[str]) -> list[str]:
    """``items`` in order without the members of ``drop``."""
    return [item for item in items if item not in drop]


def _depths(case_id: str, after: dict[str, tuple[str, ...]]) -> dict[str, int]:
    depth: dict[str, int] = {}

    def resolve(node: str, seen: tuple[str, ...]) -> int:
        if node in seen:
            raise _cycle(case_id, seen[seen.index(node) :] + (node,))
        if node not in depth:
            depth[node] = 1 + max(
                (resolve(d, seen + (node,)) for d in after[node]), default=0
            )
        return depth[node]

    for node in after:
        resolve(node, ())
    return depth


def step_graph_for(case: UsecaseCase) -> StepGraph:
    """Build one case's graph; refuse a cycle or an unknown dependency."""
    after = _runnable_after(case)
    depth = _depths(case.id, after)
    stages = tuple(
        tuple(sorted(n for n, d in depth.items() if d == level))
        for level in range(1, max(depth.values(), default=0) + 1)
    )
    return StepGraph(
        case_id=case.id,
        nodes=tuple(after),
        after=after,
        stages=stages,
        critical_path=_critical_path(after),
    )


def _critical_path(after: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    best: dict[str, tuple[str, ...]] = {}

    def resolve(node: str) -> tuple[str, ...]:
        if node not in best:
            options = [resolve(d) + (node,) for d in after[node]]
            best[node] = min(options, key=lambda p: (-len(p), p), default=(node,))
        return best[node]

    overall: tuple[str, ...] = ()
    for node in sorted(after):
        candidate = resolve(node)
        if (-len(candidate), candidate) < (-len(overall), overall):
            overall = candidate
    return overall
