"""The running agents of the verified caller (ARBORA-CAPACITY-R755).

A running agent is a WorkItem the caller owns whose status is ``leased`` or ``running``.
The registry (the WorkItem store, scoped to the verified tenant and owner) says who runs;
the engine's held leases of the run capacity cell say what each draws, summed through
:func:`arbora.core.capacity_leases.held_amount`. The read is whole or it refuses: a census
that cannot be completed within its bound is ``UNAVAILABLE``, never a truncated list.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from arbora import work_items
from arbora.api.contracts.running_agents import ModelWait, RunningAgent
from arbora.api.ops.engine_calls import engine_send_as_process, unavailable
from arbora.api.ops.run_capacity import RUN_CELL_ID
from arbora.core.capacity_leases import held_amount
from arbora.core.model_registry import model_entries
from arbora.fleet.model_slots import ModelSlots, model_limits
from arbora.security.session import use_session

__all__ = ["RUNNING_STATUSES", "EngineRunningAgents"]

#: The WorkItem statuses of a run that is executing.
RUNNING_STATUSES = frozenset({"leased", "running"})
_PAGE = 100
#: Pages the census may read before it refuses rather than answer a part.
_MAX_PAGES = 100


def _declared(metadata: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    value = metadata.get(key)
    return dict(value) if isinstance(value, dict) else None


def _agent_of(metadata: Mapping[str, Any]) -> str | None:
    route = metadata.get("a2a_route")
    if not isinstance(route, Mapping):
        return None
    name = route.get("agent_name") or route.get("agentName")
    return str(name) if name else None


def _optional_int(value: Any) -> int | None:
    return value if type(value) is int else None


def controls_of(state: str) -> list[str]:
    """The served controls that apply to an agent in ``state`` (ARBORA-CAPACITY-R756)."""
    return ["resume", "stop"] if state == "paused" else ["pause", "stop"]


def project(
    items: list[Mapping[str, Any]],
    leases: list[Mapping[str, Any]],
    *,
    tenant: str,
) -> list[RunningAgent]:
    """The running agents among ``items`` with the budget each draws from ``leases``."""
    by_item: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for lease in leases:
        if str(lease.get("tenant_ref", tenant)) == tenant:
            by_item[str(lease.get("work_item_id"))].append(lease)
    agents: list[RunningAgent] = []
    seen: set[str] = set()
    for item in items:
        item_id = str(item.get("work_item_id") or "")
        if item.get("status") not in RUNNING_STATUSES or item_id in seen:
            continue
        seen.add(item_id)
        agents.append(_agent(item, by_item.get(item_id, [])))
    return agents


def _agent(
    item: Mapping[str, Any],
    held: list[Mapping[str, Any]],
) -> RunningAgent:
    """One running agent: its identity, state, controls and budget draw."""
    item_id = str(item.get("work_item_id") or "")
    metadata = item.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    run_id = str(metadata.get("a2a_run_id") or item_id.removeprefix("work-item:"))
    state = "paused" if work_items.paused_at(item) is not None else "running"
    return RunningAgent.model_validate(
        {
            "agent_id": _agent_of(metadata),
            "run_id": run_id,
            "work_item_id": item_id,
            "stage": str(item["status"]),
            "state": state,
            "controls": controls_of(state),
            "budget_draw": {
                "slots": held_amount(held),
                "cost_budget_micros": _first_int(held, "cost_budget_micros"),
                "token_budget": _first_int(held, "token_budget"),
                "declared_budget": _declared(metadata, "run_budget"),
                "declared_usage": _declared(metadata, "run_usage"),
            },
        }
    )


def _with_wait(agent: RunningAgent, slots: ModelSlots | None) -> RunningAgent:
    """``agent`` with its place in the line of a model, if it waits in this process."""
    line = None if slots is None else slots.line_of(agent.run_id)
    if line is None:
        return agent
    return agent.model_copy(update={"waits_for_model": ModelWait(**line)})


def _with_waits(
    agents: list[RunningAgent], slots: ModelSlots | None
) -> list[RunningAgent]:
    return [_with_wait(agent, slots) for agent in agents]


def _first_int(leases: list[Mapping[str, Any]], key: str) -> int | None:
    values = [v for v in (_optional_int(lease.get(key)) for lease in leases) if v]
    return sum(values) if values else None


class EngineRunningAgents:
    """``RunningAgents`` over the WorkItem registry and the engine's capacity status."""

    def limits(self, context: Any) -> list[dict[str, Any]]:
        """Each configured model endpoint's limit and its source (ARBORA-CAPACITY-R752)."""
        config = context.services.get("config")
        entries = {} if config is None else model_entries(config)
        return model_limits(entries, context.services.get("model_slots"))

    async def running(self, context: Any, *, identity: Any) -> list[RunningAgent]:
        caller = context.caller
        session = getattr(caller, "session", None)
        engine = context.services.get("task_plan_work_engine")
        if session is None or session.tenant != caller.tenant or engine is None:
            raise unavailable("the running-agents registry is not composed")
        tenant = str(caller.tenant)
        owner_ref = identity.owner_ref(session)
        items = await asyncio.to_thread(
            self._owned_running, engine, session, tenant, owner_ref, identity
        )
        leases = await self._leases(context, tenant) if items else []
        agents = project(items, leases, tenant=tenant)
        return _with_waits(agents, context.services.get("model_slots"))

    async def control(
        self, context: Any, *, identity: Any, run_id: str, pause: bool
    ) -> RunningAgent:
        """Pause or resume one run the caller owns, in the run's durable record.

        A run that is not among the caller's own running agents (absent, ended, or
        another owner's) is ``NOT_FOUND`` without saying which; a run already in the
        requested state is ``CONFLICT``.
        """
        from arbora.api.invoke.pipeline import OperationRefused

        owned = await self.running(context, identity=identity)
        agent = next((a for a in owned if a.run_id == run_id), None)
        if agent is None:
            raise OperationRefused("NOT_FOUND", {"resource": "agent"})
        if (agent.state == "paused") == pause:
            raise OperationRefused("CONFLICT", {"state": agent.state})
        engine = context.services.get("task_plan_work_engine")
        with use_session(context.caller.session):
            written = await asyncio.to_thread(
                work_items.write_pause, engine, agent.work_item_id, paused=pause
            )
        if not written:
            raise OperationRefused("NOT_FOUND", {"resource": "agent"})
        return agent.model_copy(
            update={
                "state": "paused" if pause else "running",
                "controls": controls_of("paused" if pause else "running"),
            }
        )

    @staticmethod
    def _owned_running(
        engine: Any, session: Any, tenant: str, owner_ref: str, identity: Any
    ) -> list[Mapping[str, Any]]:
        found: list[Mapping[str, Any]] = []
        cursor: str | None = None
        with use_session(session):
            for _ in range(_MAX_PAGES):
                page = engine.work_items.list(
                    tenant=tenant,
                    kind="orchestrator_task",
                    metadata_match={
                        "a2a_schema": identity.metadata_schema,
                        "a2a_owner_ref": owner_ref,
                    },
                    cursor=cursor,
                    limit=_PAGE,
                )
                found += [
                    row
                    for row in page["items"]
                    if row.get("status") in RUNNING_STATUSES
                    and identity.owned(row, owner_ref)
                ]
                cursor = page.get("next_cursor")
                if cursor is None:
                    return found
        raise unavailable("the running-agents census exceeds its bound")

    @staticmethod
    async def _leases(context: Any, tenant: str) -> list[Mapping[str, Any]]:
        leases: list[Mapping[str, Any]] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            # The items are the caller's own; only their leases leave ``project``.
            answer = await engine_send_as_process(
                context,
                "CapacityStatus",
                {
                    "request": {
                        "cell_id": RUN_CELL_ID,
                        "cursor": cursor,
                        "lease_id": None,
                        "max_count": _PAGE,
                        "schema_version": "1",
                        "tenant_ref": tenant,
                    }
                },
                scope="capacity:read",
            )
            page = answer.get("leases") if isinstance(answer, Mapping) else None
            if not isinstance(page, list):
                raise unavailable("the engine capacity status is malformed")
            leases += [lease for lease in page if isinstance(lease, Mapping)]
            cursor = answer.get("next_cursor")
            if cursor is None:
                return leases
        raise unavailable("the running-agents lease census exceeds its bound")
