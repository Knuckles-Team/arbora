"""The question's hop graph as a dependency-ordered task graph (ARBORA-FLEET-R100).

A catalogue question chains its hops as a dependency graph, not a line: every
hop declares the hops it needs (``after``, ORG-CATALOGUE-R011), hops with no
ordering between them run in parallel, and the question carries its parallel
stages, its critical path and one checkable claim bound to the run loop's
fan-out (MERISTEM-RUN-R021). This module turns one validated question into that
graph — nodes, ``after`` edges, the topological layering, the critical path —
and computes the run's admission priority (its declared urgency, then its
critical-path length; ``contracts/usecase-hop-fanout.md``).

arbora holds no scheduler of its own: the graph is handed to the run loop's
task-graph fan-out (``arbora.usecase.fanout``), which refuses a cyclic graph
(``TASK_GRAPH_CYCLE``) or an unknown dependency (``TASK_GRAPH_DEPENDENCY_UNKNOWN``)
before any node runs. This module refuses the same two codes at construction,
so a broken graph never reaches a run.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.catalogue import UsecaseQuestion

__all__ = [
    "HOP_BAND_MAX",
    "UsecaseHopGraph",
    "hop_graph_for",
    "run_priority",
]

#: The catalogue's hop band ceiling (ORG-CATALOGUE-R003: 1 to 40 hops). The run
#: priority packs the declared urgency above the critical-path length on this
#: bound, so a more urgent question always outranks a less urgent one.
HOP_BAND_MAX = 40

_NODE_PREFIX = "hop-"


def _node_id(position: int) -> str:
    return f"{_NODE_PREFIX}{position}"


@dataclass(frozen=True, slots=True)
class UsecaseHopGraph:
    """One question's hops as a dependency graph.

    ``nodes`` are 1-based hop positions rendered as ``hop-<n>``; ``after`` maps
    each node to the nodes it needs; ``stages`` is the topological layering
    (stage 1 runs first, every node of a stage may run at once);
    ``critical_path`` is the longest dependency chain, deterministically the
    longest-then-lexicographic-smallest one.
    """

    question_id: str
    nodes: tuple[str, ...]
    after: dict[str, tuple[str, ...]]
    stages: tuple[tuple[str, ...], ...]
    critical_path: tuple[str, ...]

    @property
    def critical_path_length(self) -> int:
        return len(self.critical_path)

    def as_task_graph(self) -> dict[str, Any]:
        """The wire shape the run loop's fan-out consumes (MERISTEM-RUN-R021).

        Nodes with ``after`` dependencies — the shape ``meristem/harness/
        task_graph.py`` owns. arbora states the graph; it schedules nothing.
        """
        return {
            "question_id": self.question_id,
            "nodes": [
                {"id": node, "after": list(self.after[node])} for node in self.nodes
            ],
            "stages": [list(stage) for stage in self.stages],
            "critical_path": list(self.critical_path),
        }


def _position_from_text(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        return -1


def _resolve_dependency(
    question: UsecaseQuestion, entry: int | str, position: int
) -> str:
    """One ``after`` entry to a node id, refusing an unknown dependency."""
    if isinstance(entry, bool):
        raise _dependency_unknown(question.id, position, entry)
    if isinstance(entry, int):
        if 1 <= entry <= len(question.hops):
            return _node_id(entry)
        raise _dependency_unknown(question.id, position, entry)
    return _resolve_named(question, str(entry).strip(), position)


def _resolve_named(question: UsecaseQuestion, text: str, position: int) -> str:
    node_ids = {_node_id(n) for n in range(1, len(question.hops) + 1)}
    if text.startswith(_NODE_PREFIX):
        candidate = text
    else:
        number = _position_from_text(text)
        candidate = _node_id(number) if 1 <= number <= len(question.hops) else text
    if candidate in node_ids:
        return candidate
    return _resolve_by_node_name(question, text, position)


def _resolve_by_node_name(question: UsecaseQuestion, text: str, position: int) -> str:
    positions = [
        index + 1 for index, hop in enumerate(question.hops) if hop.node == text
    ]
    if len(positions) == 1:
        return _node_id(positions[0])
    if positions:
        raise OperationRefused(
            "TASK_GRAPH_DEPENDENCY_UNKNOWN",
            {
                "question": question.id,
                "hop": position,
                "after": text,
                "reason": "the entry names more than one hop",
            },
        )
    raise _dependency_unknown(question.id, position, text)


def _dependency_unknown(
    question_id: str, position: int, entry: Any
) -> OperationRefused:
    return OperationRefused(
        "TASK_GRAPH_DEPENDENCY_UNKNOWN",
        {
            "question": question_id,
            "hop": position,
            "after": entry,
            "reason": "the hop this entry names is not in the question",
        },
    )


def _cycle(question_id: str, members: tuple[str, ...]) -> OperationRefused:
    return OperationRefused(
        "TASK_GRAPH_CYCLE",
        {
            "question": question_id,
            "cycle": list(members),
            "reason": "a hop depends on itself through its dependencies",
        },
    )


def hop_graph_for(question: UsecaseQuestion) -> UsecaseHopGraph:
    """Build one question's graph; refuse a cycle or an unknown dependency.

    Both refusals happen before any node runs, with the run loop's own codes
    (MERISTEM-RUN-R021): ``TASK_GRAPH_CYCLE`` and
    ``TASK_GRAPH_DEPENDENCY_UNKNOWN``.
    """
    if not question.hops:
        raise OperationRefused(
            "TASK_GRAPH_DEPENDENCY_UNKNOWN",
            {"question": question.id, "reason": "the question chains no hops"},
        )
    after: dict[str, tuple[str, ...]] = {}
    for position, hop in enumerate(question.hops, start=1):
        node = _node_id(position)
        dependencies: list[str] = []
        for entry in hop.after:
            resolved = _resolve_dependency(question, entry, position)
            if resolved not in dependencies:
                dependencies.append(resolved)
        after[node] = tuple(dependencies)
    stages = _layer(question.id, after)
    critical_path = _critical_path(question.id, after)
    return UsecaseHopGraph(
        question_id=question.id,
        nodes=tuple(
            _node_id(position) for position in range(1, len(question.hops) + 1)
        ),
        after=after,
        stages=stages,
        critical_path=critical_path,
    )


def _layer(
    question_id: str, after: dict[str, tuple[str, ...]]
) -> tuple[tuple[str, ...], ...]:
    """The topological layering: a node's stage is one past its deepest need."""
    depth: dict[str, int] = {}

    def resolve(node: str, seen: tuple[str, ...]) -> int:
        if node in depth:
            return depth[node]
        if node in seen:
            raise _cycle(question_id, seen[seen.index(node) :] + (node,))
        value = 1 + max(
            (resolve(dep, seen + (node,)) for dep in after[node]), default=0
        )
        depth[node] = value
        return value

    for node in after:
        resolve(node, ())
    layered: dict[int, list[str]] = {}
    for node, value in depth.items():
        layered.setdefault(value, []).append(node)
    return tuple(tuple(sorted(layered[stage])) for stage in sorted(layered))


def _critical_path(
    question_id: str, after: dict[str, tuple[str, ...]]
) -> tuple[str, ...]:
    """The longest dependency chain; ties break to the lexicographically first.

    Every node's own chain is checked for a cycle on the way (the run loop's
    ``TASK_GRAPH_CYCLE``), so a cyclic graph is refused here too.
    """
    best: dict[str, tuple[str, ...]] = {}

    def resolve(node: str, seen: tuple[str, ...]) -> tuple[str, ...]:
        if node in best:
            return best[node]
        if node in seen:
            raise _cycle(question_id, seen[seen.index(node) :] + (node,))
        options = [resolve(dep, seen + (node,)) + (node,) for dep in after[node]]
        chosen = min(options, key=lambda path: (-len(path), path), default=(node,))
        best[node] = chosen
        return chosen

    overall: tuple[str, ...] = ()
    for node in sorted(after):
        candidate = resolve(node, ())
        if (-len(candidate), candidate) < (-len(overall), overall):
            overall = candidate
    return overall


def run_priority(question: UsecaseQuestion, graph: UsecaseHopGraph) -> int:
    """The run's admission priority (ARBORA-FLEET-R100).

    The declared urgency orders first; the critical-path length breaks ties.
    The engine's WorkItem admission holds one integer, so the two keys are
    packed on the catalogue's hop band ceiling: ``urgency * (HOP_BAND_MAX + 1)
    + critical-path length`` — monotone in both keys, and a question that
    declares no urgency (0) is ordered purely by its critical path.
    """
    urgency = max(0, question.urgency)
    return urgency * (HOP_BAND_MAX + 1) + graph.critical_path_length
