"""The running agents of the verified caller (ARBORA-CAPACITY-R755).

A running agent is a WorkItem the caller owns whose status is ``leased`` or ``running``.
The registry (the WorkItem store, scoped to the verified tenant and owner) says who runs;
the engine's held leases of the run capacity cell say what each draws, summed through
:func:`arbora.core.capacity_leases.held_amount`. The list is read to its end. A pause finds
its run and the tree above it by their own records, so no number of runs is in its way.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from arbora import work_items
from arbora.api.contracts.running_agents import ModelWait, RunningAgent
from arbora.api.ops.engine_calls import engine_send_as_process, unavailable
from arbora.core.all_pages import all_pages, all_pages_now
from arbora.core.capacity_leases import held_amount
from arbora.core.model_registry import model_entries
from arbora.fleet.model_slots import ModelSlots, model_limits
from arbora.fleet.run_tree import (
    RUNNING_STATUSES,
    RunTrees,
    line_of,
    parent_of,
    paused_in,
    run_id_of,
)
from arbora.run_origin import controls_every_run
from arbora.security.session import use_session

__all__ = ["RUNNING_STATUSES", "EngineRunningAgents"]

_PAGE = 100
#: The capacity cell of a tenant whose leases name a run.
RUN_CELL_ID = "run:agents"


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


def controls_of(paused_itself: bool) -> list[str]:
    """The served controls that apply to an agent (ARBORA-CAPACITY-R756).

    An agent that only a pause above it holds can be paused for itself; it then stays
    paused when the tree goes on.
    """
    return ["resume", "stop"] if paused_itself else ["pause", "stop"]


def _running_once(items: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The items that run, each one time."""
    running = (item for item in items if item.get("status") in RUNNING_STATUSES)
    return list(
        {str(item.get("work_item_id") or ""): item for item in running}.values()
    )


def _by_item(
    leases: Iterable[Mapping[str, Any]], tenant: str
) -> dict[str, list[Mapping[str, Any]]]:
    held: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for lease in leases:
        if str(lease.get("tenant_ref", tenant)) == tenant:
            held[str(lease.get("work_item_id"))].append(lease)
    return held


def project(
    items: list[Mapping[str, Any]],
    leases: list[Mapping[str, Any]],
    *,
    tenant: str,
) -> list[RunningAgent]:
    """The running agents among ``items`` with the budget each draws from ``leases``."""
    held, running = _by_item(leases, tenant), _running_once(items)
    trees = RunTrees(running)
    return [
        _agent(item, held[str(item.get("work_item_id") or "")], trees.paused_by(item))
        for item in running
    ]


def _agent(
    item: Mapping[str, Any],
    held: list[Mapping[str, Any]],
    paused_by: list[str],
) -> RunningAgent:
    """One running agent: its identity, state, controls and budget draw."""
    item_id = str(item.get("work_item_id") or "")
    metadata = item.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    run_id = run_id_of(item)
    return RunningAgent.model_validate(
        {
            "agent_id": _agent_of(metadata),
            "run_id": run_id,
            "work_item_id": item_id,
            "stage": str(item["status"]),
            "state": "paused" if paused_by else "running",
            "controls": controls_of(run_id in paused_by),
            "parent_run_id": parent_of(item) or None,
            "paused_by": paused_by,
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


def _leases_of(answer: Any) -> list[Mapping[str, Any]]:
    held = answer.get("leases") if isinstance(answer, Mapping) else None
    if not isinstance(held, list):
        raise unavailable("the engine capacity status is malformed")
    return [lease for lease in held if isinstance(lease, Mapping)]


def _absent() -> Exception:
    from arbora.api.invoke.pipeline import OperationRefused

    return OperationRefused("NOT_FOUND", {"resource": "agent"})


def _only_its_person() -> Exception:
    from arbora.api.invoke.pipeline import OperationRefused

    return OperationRefused("CONFLICT", {"state": "paused", "reason": "owner_resumes"})


def _require_change(run_id: str, paused_by: list[str], pause: bool) -> None:
    """Refuse a pause of a run that is paused for itself, and a resume of one that is not."""
    from arbora.api.invoke.pipeline import OperationRefused

    if (run_id in paused_by) == pause:
        state = "paused" if paused_by else "running"
        raise OperationRefused("CONFLICT", {"state": state})


class _OwnRuns:
    """The runs that one caller sees and controls; each method blocks its thread."""

    def __init__(self, engine: Any, session: Any, identity: Any) -> None:
        self._engine, self._session, self._identity = engine, session, identity
        self._owner_ref = identity.owner_ref(session)

    def running(self) -> list[Mapping[str, Any]]:
        """All of them that run now, read to the end."""
        with use_session(self._session):
            return [
                row for page in self._pages({}) for row in self._mine(page["items"])
            ]

    def line(self, run_id: str) -> list[Mapping[str, Any]]:
        """The run and those above it, each by its own record."""
        with use_session(self._session):
            item = self._run(run_id)
            if item is None:
                raise _absent()
            return line_of(item, self._run)

    def write_pause(self, line: list[Mapping[str, Any]], pause: bool) -> bool:
        first, own = (str(line[at]["work_item_id"]) for at in (-1, 0))
        with use_session(self._session):
            return work_items.write_pause(
                self._engine, first, paused=pause, item_id=own
            )

    def _run(self, run_id: str) -> Mapping[str, Any] | None:
        """One running run by its id, which names its record or stands in it."""
        if not run_id:
            return None
        item = self._named(run_id)
        if item is not None and run_id_of(item) == run_id:
            return next(iter(self._controlled(item)), None)
        return self._saying(run_id) or self._of_anybody(run_id)

    def _saying(self, run_id: str) -> Mapping[str, Any] | None:
        """The own run whose record names itself ``run_id``."""
        pages = self._pages({"a2a_run_id": run_id})
        return next((row for page in pages for row in self._mine(page["items"])), None)

    def _of_anybody(self, run_id: str) -> Mapping[str, Any] | None:
        """The run of another person for an administrator; only the process lists it."""
        if not controls_every_run(self._session):
            return None
        pages = self._listed({"a2a_run_id": run_id}, work_items.own_runs(self._engine))
        rows = (row for page in pages for row in page["items"])
        return next((row for row in rows if self._controlled(row)), None)

    def _named(self, run_id: str) -> Mapping[str, Any] | None:
        try:
            item_id = self._identity.opaque_work_item_id(run_id)
        except ValueError:  # the id of a plan run stands in its record only
            return None
        return self._record(item_id)

    def _record(self, item_id: str) -> Mapping[str, Any] | None:
        """The record of a run; the engine shows other people's only to the process."""
        item = work_items.get_work_item(self._engine, item_id)
        if item is not None or not controls_every_run(self._session):
            return item
        return work_items.get_work_item(work_items.own_runs(self._engine), item_id)

    def _pages(self, match: Mapping[str, str]) -> Iterator[Any]:
        return self._listed({"a2a_owner_ref": self._owner_ref, **match}, self._engine)

    def _listed(self, match: Mapping[str, str], engine: Any) -> Iterator[Any]:
        def read(cursor: str | None) -> Any:
            return engine.work_items.list(
                tenant=str(self._session.tenant),
                kind="orchestrator_task",
                metadata_match={"a2a_schema": self._identity.metadata_schema, **match},
                cursor=cursor,
                limit=_PAGE,
            )

        return all_pages_now(read)

    def _controlled(self, item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """The run if the caller may control it; an administrator any run."""
        if self._mine([item]) or not controls_every_run(self._session):
            return self._mine([item])
        known = self._identity.owned(item, work_items.owner_ref_of(item))
        return [item] if known and item.get("status") in RUNNING_STATUSES else []

    def require_may_go_on(self, first: Mapping[str, Any], pause: bool) -> None:
        """A run that no process holds goes on with the rights of whoever resumes it.

        So only its own person resumes such a run.
        """
        if not pause and self._left_alone(first):
            raise _only_its_person()

    def _left_alone(self, first: Mapping[str, Any]) -> bool:
        """Whether the run is somebody else's and no process works on it any more."""
        if self._mine([first]):
            return False
        with use_session(self._session):
            held = work_items.get_work_item(
                work_items.own_runs(self._engine), str(first["work_item_id"])
            )
        until = int((held or {}).get("lease_expires_at_ms") or 0)
        return until <= time.time() * 1000

    def _mine(self, rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        return [
            row
            for row in rows
            if row.get("status") in RUNNING_STATUSES
            and self._identity.owned(row, self._owner_ref)
        ]


def _own_runs(context: Any, identity: Any) -> _OwnRuns:
    caller = context.caller
    session = getattr(caller, "session", None)
    engine = context.services.get("task_plan_work_engine")
    if session is None or session.tenant != caller.tenant or engine is None:
        raise unavailable("the running-agents registry is not composed")
    return _OwnRuns(engine, session, identity)


class EngineRunningAgents:
    """``RunningAgents`` over the WorkItem registry and the engine's capacity status."""

    def limits(self, context: Any) -> list[dict[str, Any]]:
        """Each configured model endpoint's limit and its source (ARBORA-CAPACITY-R752)."""
        config = context.services.get("config")
        entries = {} if config is None else model_entries(config)
        return model_limits(entries, context.services.get("model_slots"))

    async def running(self, context: Any, *, identity: Any) -> list[RunningAgent]:
        items = await self._items(context, identity)
        tenant = str(context.caller.tenant)
        leases = await self._leases(context, tenant) if items else []
        agents = project(items, leases, tenant=tenant)
        return _with_waits(agents, context.services.get("model_slots"))

    async def _items(self, context: Any, identity: Any) -> list[Mapping[str, Any]]:
        own = _own_runs(context, identity)
        return await asyncio.to_thread(own.running)

    async def control(
        self, context: Any, *, identity: Any, run_id: str, pause: bool
    ) -> RunningAgent:
        """Pause or resume one run the caller owns, and with it all runs below it.

        The pause stands in the durable record of the first run of the tree, which is
        found from the record of the run itself. A run that is not running for the caller
        (absent, ended, or another owner's) is ``NOT_FOUND`` without saying which; a run
        already in the requested state is ``CONFLICT``. A run can be resumed for itself
        while a pause above still holds it; the answer then still says ``paused``.
        """
        own = _own_runs(context, identity)
        line = await asyncio.to_thread(own.line, run_id)
        paused_by = paused_in(line)
        _require_change(run_id, paused_by, pause)
        await asyncio.to_thread(own.require_may_go_on, line[-1], pause)
        if not await asyncio.to_thread(own.write_pause, line, pause):
            raise _absent()
        above = [one for one in paused_by if one != run_id]
        return _agent(line[0], [], [run_id, *above] if pause else above)

    @staticmethod
    async def _leases(context: Any, tenant: str) -> list[Mapping[str, Any]]:
        # The items are the caller's own; only their leases leave ``project``.
        def read(cursor: str | None) -> Any:
            request = {
                "cell_id": RUN_CELL_ID,
                "cursor": cursor,
                "lease_id": None,
                "max_count": _PAGE,
                "schema_version": "1",
                "tenant_ref": tenant,
            }
            return engine_send_as_process(
                context, "CapacityStatus", {"request": request}, scope="capacity:read"
            )

        leases: list[Mapping[str, Any]] = []
        async for page in all_pages(read):
            leases += _leases_of(page)
        return leases
