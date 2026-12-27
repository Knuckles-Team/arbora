"""The one ``HostPorts`` record arbora hands the harness (ARBORA-HOST-R040.2).

``build_host_ports`` composes every provider the served host owns into the record that
``HostContext.runs.ports`` holds and every run entry point passes to the harness. No
provider is registered in harness module state: a run carries its own record.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

from arbora.mcp_server import harness_host
from arbora.mcp_server.host_context import HostContext

__all__ = ["bind_host_ports_of", "bound_service", "build_host_ports"]

logger = logging.getLogger(__name__)


def shaped_run_plan(plan: Any, owner: Any) -> Any:
    """The decided plan with an A2A run's enforced tool subset."""
    from arbora.a2a.tool_subset import plan_with_subset

    plan = plan_with_subset(plan, owner)  # ARBORA-A2A-R002.2.1: the enforced subset
    return _with_checked_instructions(plan, getattr(owner, "definition", None))


def _with_checked_instructions(plan: Any, definition: Any) -> Any:
    """ARBORA-OPS-R872: the instructions of the agent that was checked, and no other."""
    if definition is None:
        return plan
    return dataclasses.replace(plan, instructions=definition.instructions)


def bound_service(services: Any, name: str) -> Any:
    """A capacity binding of the served composition, or ``None`` without it."""
    runtime = getattr(services, "runtime", None)
    return (getattr(runtime, "bindings", None) or {}).get(name)


def build_host_ports(
    host: HostContext,
    *,
    services: Any = None,
    seams: Any = None,
    multiplexer: Any = None,
) -> Any:
    """The ``HostPorts`` of the served host.

    ``services`` and ``seams`` compose the engine-backed ports (decision, checkpoint,
    approval, changeset); without ``services`` only the harness-local providers bind.
    ``multiplexer`` is the served fleet multiplexer, or ``None`` when no fleet is served.
    """
    import asyncio
    from functools import partial

    from meristem.host_ports import NativeToolsetProvider
    from meristem.runtime.program_pool import ProgramWorkers

    from arbora.a2a.agent_steps import run_agent_step
    from arbora.a2a.checkpoint import checkpoint_store
    from arbora.agent_host.declared_ways import RunWays
    from arbora.agent_host.harness_cycle import HostProbeProvider
    from arbora.agent_host.port_backends import TERMINALS
    from arbora.agent_runs import (
        decide_run,
        read_own_history,
        record_run_event,
        step_gate,
        watcher_of_run,
    )
    from arbora.api.domain.agent_host.host_port_adapters import bind_host_ports
    from arbora.core.inside_calls import inside_calls_port
    from arbora.core.run_bounds import configured, said_at_the_start
    from arbora.current_plan_publication import publication_scope
    from arbora.fleet import client_toolsets
    from arbora.fleet.budgeted_model import BudgetedTools
    from arbora.fleet.gated_model import current_run, model_resolver
    from arbora.mcp_server.cut_off_calls import CutOff
    from arbora.mcp_server.program_effects import CallEffects, MoreChanges
    from arbora.run_records import RUN_RECORDS
    from arbora.tree_budgets import TreeBudgets

    slot = host.runs.ports
    # The accepted packs of the served fleet; a call that goes past it is judged by them.
    packs = getattr(getattr(multiplexer, "fleet", None), "declarations", None)

    def emit(event: dict[str, Any]) -> None:
        ports = slot.ports
        if ports is not None:
            ports.emit_run_event(event)

    def build_toolset(tool_names: list[str], toolset_id: str) -> Any:
        return harness_host.build_toolset(
            host.caches.tools, tool_names, toolset_id, emit
        )

    # The engine is resolved when a run binds, never at composition.
    store = checkpoint_store(host.engine.served)
    record_events = partial(
        record_run_event,
        engine_provider=host.engine.served,
        notify=TERMINALS.note,
        put=RUN_RECORDS.put,
    )
    bound = partial(bound_service, services)
    # The requests and the tools of a run write to the account of its tree together.
    budgets = TreeBudgets(partial(bound, "task_plan_work_engine"))
    intent = harness_host.intent_call(host.caches.tools, emit)
    limits = configured(host.config)
    logger.info(said_at_the_start(limits))
    base: dict[str, Any] = {
        "decide": partial(decide_run, config=host.config, shape_plan=shaped_run_plan),
        "models": model_resolver(bound, host.config, budgets),
        "scaffold_publication": publication_scope,
        "native": NativeToolsetProvider(
            available_tools=partial(harness_host.available_tools, host.caches.tools),
            build_toolset=build_toolset,
        ),
        "fleet": (
            harness_host.fleet_catalog_view(multiplexer)
            if multiplexer is not None
            else None
        ),
        "remote": client_toolsets.remote_toolset_provider(host.config, packs),
        "tool_client": partial(
            client_toolsets.open_tool_client, config=host.config, declarations=packs
        ),
        "keepalive": partial(harness_host.keepalive, host.authority),
        "probe": HostProbeProvider(slot.current),
        "tool_scope": BudgetedTools(budgets, current_run),
        "run_history": read_own_history,
        "step_gate": step_gate,
        "alternatives": RunWays(),
        # One pool for this process: runs, programs of a caller and the recursive runner.
        "program_workers": ProgramWorkers(),
        "cut_off_calls": CutOff(intent, current_run),
        "call_effect": CallEffects(partial(_fleet_gateway, services), current_run),
        "durable_run_events": inside_calls_port(watcher_of_run),
        "more_changes": MoreChanges(intent, current_run, limits.program.changes),
        "agent_steps": partial(run_agent_step, lambda: host.runs.a2a.authority),
        **_ecosystem_ports(host, services, emit),
    }
    if services is None:
        return bind_host_ports(**base, checkpoint_store=store, events=record_events)
    else:
        from arbora.agent_host.host_port_composition import compose_host_ports

        return compose_host_ports(
            services,
            wait=asyncio.sleep,
            checkpoint_store=store,
            events=record_events,
            seams=seams,
            base=base,
        )


def _fleet_gateway(services: Any) -> Any:
    """The gateway of the served fleet, or ``None`` before it is composed."""
    bindings = getattr(getattr(services, "runtime", None), "bindings", None) or {}
    return bindings.get("fleet_gateway")


def _ecosystem_ports(host: HostContext, services: Any, emit: Any) -> dict[str, Any]:
    """What a run is told before its first request (ARBORA-FLEET-R170); none without services."""
    if services is None:
        return {}
    from arbora.agent_host.ecosystem_ports import brief_port, look_port
    from arbora.agent_host.host_port_composition import (
        active_run_ref,
        run_principal_call,
    )
    from arbora.agent_host.memory_port import MemoryOfRuns
    from arbora.agent_runs import client_of_run, read_own_history, run_tools
    from arbora.fleet.gated_model import current_run

    call = run_principal_call(services)
    intent = harness_host.intent_call(host.caches.tools, emit)
    return {
        "ecosystem_brief": brief_port(call, active_run_ref),
        "ecosystem_look": look_port(call, intent, active_run_ref, run_tools),
        "run_memory": MemoryOfRuns(call, current_run, client_of_run, read_own_history),
    }


def _reach_person(person: str, text: str) -> None:
    """Bring a word of the host to a person by the way that the operator configured."""
    from arbora.api.domain.fleet.outbox_consumer import notify_each
    from arbora.messaging.service import ReachNotifier

    notify_each(ReachNotifier(), [person], text)


def bind_host_ports_of(host: HostContext, **composition: Any) -> None:
    """Build the record and hold it on ``host.runs.ports``."""
    host.runs.ports.bind(build_host_ports(host, **composition), _reach_person)
