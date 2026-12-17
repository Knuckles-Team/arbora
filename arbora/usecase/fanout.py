"""The run loop's task-graph fan-out, behind one port (ARBORA-FLEET-R100).

The use-case run hands the question's hop graph to the run loop's
dependency-ordered fan-out (MERISTEM-RUN-R021): each topological stage runs in
parallel and a node starts as soon as the nodes it depends on finish. The run
loop owns the scheduler (``meristem/harness/task_graph.py`` beside the fan-out
budget of ``meristem/harness/fanout.py`` — ``contracts/usecase-hop-fanout.md``);
arbora holds no scheduler of its own and never simulates one.

MERISTEM-RUN-R021 is filed but not merged: the published meristem has no
``meristem.harness.task_graph`` yet. Until it ships, :func:`task_graph_fanout`
refuses ``UPGRADE_REQUIRED`` naming the row — the stub behind the interface.
A use-case run is therefore never admitted against a fan-out that cannot run
it (the ARBORA-OPS-R913 doctrine: no run is reported started that did not
start).
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.hop_graph import UsecaseHopGraph

__all__ = ["TaskGraphFanout", "task_graph_fanout"]

#: The capability the production binding resolves, named by its spec row.
_TASK_GRAPH_CAPABILITY = "meristem.run.task_graph_fanout"
_TASK_GRAPH_ROW = "MERISTEM-RUN-R021"


@runtime_checkable
class TaskGraphFanout(Protocol):
    """The run loop's fan-out entry: one task graph in, its receipt out.

    The provider refuses ``TASK_GRAPH_CYCLE`` and
    ``TASK_GRAPH_DEPENDENCY_UNKNOWN`` before any node runs; the consumer lets
    the run report them (``contracts/usecase-hop-fanout.md``).
    """

    async def submit(
        self, graph: UsecaseHopGraph, *, run_ref: str
    ) -> dict[str, Any]: ...


def task_graph_fanout() -> TaskGraphFanout:
    """The production fan-out, or the named refusal while R021 is unmerged.

    The stub is deliberate: MERISTEM-RUN-R021 is filed but not merged, and the
    installed meristem (6.1.x) ships no ``meristem.harness.task_graph``. This
    binding names no entry that does not exist — when the row lands, the
    binding adopts the run loop's real entry and this refusal goes away with
    it. Until then every use-case run refuses here, before admission.
    """
    raise OperationRefused(
        "UPGRADE_REQUIRED",
        {
            "capability": _TASK_GRAPH_CAPABILITY,
            "row": _TASK_GRAPH_ROW,
            "reason": (
                "the run loop's task-graph fan-out has not shipped in the "
                "installed meristem; MERISTEM-RUN-R021 owns it and the binding "
                "adopts its entry when the row lands"
            ),
        },
    )
