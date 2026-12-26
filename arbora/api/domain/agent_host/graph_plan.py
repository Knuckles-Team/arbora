"""The plan of a run whose graph is fixed (ARBORA-A2A-R043).

No model plans here: the steps, their order and their agents stand in the durable record
of the run. The engine still admits the plan where arbora is set up to ask it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from arbora.core.run_graph import GraphStep, RunGraph

__all__ = ["plan_of_graph", "proposal_of_graph"]


def proposal_of_graph(graph: RunGraph) -> dict[str, Any]:
    """The graph as the engine is asked to admit it."""
    return {
        "tasks": [
            {
                "task_id": step.step_id,
                "prompt": graph.prompt_of(step),
                "depends_on": list(step.after),
            }
            for step in graph.steps
        ],
        "output_task_id": graph.output,
    }


def _task(graph: RunGraph, step: GraphStep) -> Any:
    from meristem.graph import RunTask
    from meristem.host_ports import AgentPin

    agent = step.agent
    pin = (
        None
        if agent is None
        else AgentPin(agent.agent_id, agent.version, agent.definition_digest)
    )
    # The answer is written also when a step has no result: it says what is missing.
    last = step.step_id == graph.output and bool(step.after)
    return RunTask(
        task_id=step.step_id,
        prompt=graph.prompt_of(step),
        depends_on=step.after,
        agent=pin,
        starts_after="end" if last else "success",
    )


def _times(bound: int | None, steps: int) -> int | None:
    return None if bound is None else bound * steps


def _tree_budget(budget: Any, steps: int) -> Any:
    """The budget of the run and of every agent below it, whose use counts here too.

    Each step has what the operator allows one run.
    """
    return replace(
        budget,
        request_limit=_times(budget.request_limit, steps),
        tool_calls_limit=_times(budget.tool_calls_limit, steps),
        total_tokens_limit=_times(budget.total_tokens_limit, steps),
    )


def plan_of_graph(
    base: Any, graph: RunGraph, admitted: Mapping[str, Any] | None = None
) -> Any:
    """``base`` with the graph as its steps; ``admitted`` is the engine's plan of it."""
    from meristem.graph import DependencyPlan

    held = admitted or {}
    plan = DependencyPlan(
        tasks=tuple(_task(graph, step) for step in graph.steps),
        output_task_id=graph.output,
        max_concurrency=int(held.get("max_concurrency") or len(graph.steps)),
        plan_id=str(held.get("plan_digest") or graph.digest),
    )
    return replace(
        base,
        steps=(),
        tool_names=(),
        budget=_tree_budget(base.budget, len(graph.steps)),
        dependency_plan=plan,
        harness=replace(base.harness, own_tools=False),
    )
