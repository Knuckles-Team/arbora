"""A run that follows a graph: its plan, its name to a person, and what is missing at its end.

The graph stands in the durable record of the run (ARBORA-A2A-R043). The harness carries it
out and starts the agent of each step through ``arbora.a2a.agent_steps``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from arbora.core.run_sources import current_sources

__all__ = ["admitted_plan", "asker_of", "follows_plan", "with_missing"]


def asker_of(definition: Any) -> str:
    """Who asks a person in this run: the agent, and its step in the graph of another run."""
    agent = str(getattr(definition, "name", "") or "")
    if not agent:
        return ""
    step = getattr(definition, "parent_step", None) or {}
    told = {"agent": agent, "step": step.get("label"), "above": step.get("run_id")}
    return json.dumps({key: value for key, value in told.items() if value})


def _led(owner: Any) -> Any:
    """The graph that the run follows and its ended steps; ``None`` for any other run."""
    return getattr(getattr(owner, "definition", None), "led", None)


def follows_plan(owner: Any) -> bool:
    """Whether the run follows a plan of the engine or a graph, and not its model alone."""
    planned = getattr(owner.hosted_invocation, "task_plan_config", None)
    return planned is not None or _led(owner) is not None


def admitted_plan(
    request: Any, plan: Any, owner: Any, current_native_run: Callable[[Any], Any]
) -> Any:
    """``plan`` as the run follows it: its graph, the engine's plan, or as it is."""
    led = _led(owner)
    if led is not None:
        return _graph_plan(request, plan, owner, led.graph, current_native_run)
    if owner.hosted_invocation is None:
        return plan
    from arbora.api.domain.mcp_server.task_plan_runtime import admitted_run_plan

    return admitted_run_plan(
        request,
        plan,
        owner,
        current_native_run=current_native_run,
        resolve_model=request.ports.resolve_model,
    )


def _graph_plan(
    request: Any, plan: Any, owner: Any, graph: Any, current_native_run: Any
) -> Any:
    """The plan of a fixed graph, admitted by the engine where arbora asks it."""
    if owner.hosted_invocation is None:
        from arbora.api.domain.agent_host.graph_plan import plan_of_graph

        return plan_of_graph(plan, graph)
    from arbora.api.domain.mcp_server.task_plan_runtime import admitted_graph_plan

    return admitted_graph_plan(
        request, plan, owner, graph, current_native_run=current_native_run
    )


def with_missing(output: Any, owner: Any) -> Any:
    """The answer of a run, and below it what no step delivered, said by arbora itself."""
    if not isinstance(output, str):
        return output
    below = (_undelivered(owner), _notice_of(owner))
    return "\n\n".join((output, *filter(None, below)))


def _undelivered(owner: Any) -> str:
    led = _led(owner)
    return "" if led is None else str(led.missing())


def _notice_of(owner: Any) -> str:
    """What the person of this run has to read once about their memory."""
    held = current_sources()
    ours = held is not None and held.run_id == getattr(owner, "run_id", None)
    return held.notice if held is not None and ours else ""
