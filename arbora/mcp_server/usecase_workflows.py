"""Keeps the use cases as workflows of the engine while arbora serves (ARBORA-FLEET-R099.6)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

__all__ = ["choice_of_agents", "workflow_refresh"]


def run_graphs_of(invocation: Any) -> Any:
    """The graphs of the bundled use cases, ``None`` without a catalogue."""
    runtime = getattr(getattr(invocation, "services", None), "runtime", None)
    return (getattr(runtime, "bindings", None) or {}).get("run_graphs")


def choice_of_agents(invocation: Any) -> Any:
    """Who does a request that names nobody; ``None`` without an engine to ask."""
    from arbora.a2a.choice import AgentChoice

    if invocation.engine_send is None:
        return None
    return AgentChoice(
        invocation.engine_send,
        graph=invocation.decision_graph,
        feature_schema=invocation.decision_feature_schema,
        principal=invocation.decision_principal,
        workflows=run_graphs_of(invocation),
        propose=_split_of(invocation.services),
    )


def _split_of(services: Any) -> Any:
    """Asks the model of this host for the parts of a question."""
    from arbora.fleet.gated_model import model_resolver
    from arbora.mcp_server.harness_ports import bound_service
    from arbora.mcp_server.question_split import question_split
    from arbora.tree_budgets import TreeBudgets

    config, bound = services.config, partial(bound_service, services)
    budgets = TreeBudgets(partial(bound, "task_plan_work_engine"))
    return question_split(model_resolver(bound, config, budgets), config)


def workflow_refresh(invocation: Any, a2a: Any) -> Callable[[], Awaitable[None]] | None:
    """Stores the cases that can run now; ``None`` when there is nothing to store."""
    graphs = run_graphs_of(invocation)
    send = getattr(invocation, "engine_send", None)
    if graphs is None or send is None or a2a is None:
        return None
    from arbora.usecase.workflow_records import WorkflowRecords

    async def refresh() -> None:
        tenant = invocation.decision_tenant()
        await WorkflowRecords(
            graphs,
            send,
            tenant,
            lambda graph: a2a.authority.agents.now(graph, tenant),
        ).refresh()

    return refresh
