"""Read durable RunEvents after canonical WorkItem owner admission."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any

from medulla import EngineResponseError

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.bootstrap import caller_dispatch_graph
from arbora.api.invoke.executor import ExecutionContext
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.run_calls import RunCallsParams
from arbora.api.ops.run_graph import (
    GRAPH_SCHEMA,
    MAX_GRAPH_EVENTS,
    ChildPart,
    DeclaredSpawn,
    ExecutionGraphParams,
    GraphBounds,
    declared_topology,
    nest_children,
    project_graph,
    unavailable_graph,
)
from arbora.api.ops.run_replay import (
    MAX_HISTORY_EVENTS,
    MAX_PAGE_BYTES,
    SCHEMA,
    TERMINAL_KINDS,
    RunEventsParams,
    project_page,
    unavailable,
    validate_history,
)
from arbora.api.ops.runs import (
    RunMetricsParams,
    RunNodeParams,
    project_current_plan,
    unavailable_capabilities,
)
from arbora.core.claims import claim_values
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.current_plan_reader import _project, read_native_snapshot
from arbora.run_origin import RunOriginRegistry
from arbora.run_records import Query, read_run_records
from arbora.security.anonymous import client_scope
from arbora.security.session import use_session

_RUN_STATUS = MappingProxyType(
    {
        "submitted": "pending",
        "ready": "pending",
        "leased": "running",
        "running": "running",
        "succeeded": "completed",
        "failed": "failed",
        "dead_letter": "failed",
        "cancelled": "cancelled",
    }
)


def _declared_spend(item: dict[str, Any]) -> dict[str, Any]:
    """The budget and usage the run's WorkItem recorded, passed on without arithmetic."""
    metadata = item.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    return {
        key: metadata[meta]
        for key, meta in (("budget", "run_budget"), ("usage", "run_usage"))
        if isinstance(metadata.get(meta), dict)
    }


class NativeRunReader:
    """Stateless host adapter; EG owns events and WorkItems, AU their ordering."""

    def __init__(
        self,
        engine_provider: Callable[[], Any],
        *,
        origins: RunOriginRegistry,
        config: RuntimeConfig,
    ) -> None:
        self._config = config
        self._authority = WorkItemA2AAuthority(
            engine_provider, origins=origins, config=config
        )

    async def _owned(
        self, context: ExecutionContext, run_id: str, task_id: str | None = None
    ) -> Any:
        await caller_dispatch_graph(context)
        if "kg:read" not in context.caller.effective_scopes:
            raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": ["kg:read"]})
        with use_session(context.caller.session):
            try:
                root_task_id = task_id if task_id is not None else run_id
                item = await asyncio.to_thread(
                    self._authority._authorized_item, root_task_id, "kg:read"
                )
                if item is None:
                    return None
                metadata = item.get("metadata", {})
                if not isinstance(metadata, dict):
                    return None
                stored_run_id = metadata.get("a2a_run_id")
                if "a2a_run_id" in metadata:
                    return item if stored_run_id == run_id else None
                return item if root_task_id == run_id else None
            except EngineResponseError as exc:
                raise EngineRefusal(exc.code) from exc
            except ValueError:
                return None

    async def get(
        self, *, context: ExecutionContext, run_id: str, task_id: str | None = None
    ) -> dict[str, Any]:
        item = await self._owned(context, run_id, task_id)
        status = _RUN_STATUS.get(item.get("status")) if item is not None else None
        if status is None:
            return {
                "schema_version": SCHEMA,
                "availability": "unavailable",
                "run_id": run_id,
            }
        return {
            "schema_version": SCHEMA,
            "availability": "available",
            "run_id": run_id,
            "task_id": task_id if task_id is not None else run_id,
            "status": status,
            "task_plan": {"availability": "unavailable"},
            "public_summary": {"availability": "unavailable"},
            **_declared_spend(item),
        }

    async def events(
        self, *, context: ExecutionContext, request: RunEventsParams
    ) -> dict[str, Any]:
        item = await self._owned(context, request.run_id, request.task_id)
        if item is None:
            return unavailable(request.run_id)
        loaded = await self._page(context, request, item)
        return unavailable(request.run_id) if loaded is None else loaded[1]

    async def calls(
        self, *, context: ExecutionContext, request: RunCallsParams
    ) -> list[str] | None:
        """The kept calls of an own run, the first one first; ``None`` for any other run."""
        item = await self._owned(context, request.run_id, request.task_id)
        if item is None:
            return None
        with use_session(context.caller.session):
            try:
                engine, _ = self._authority._engine()
                rows, _query = await asyncio.to_thread(
                    read_run_records,
                    engine,
                    item,
                    "e.event_type = 'tool_call'",
                    "e.payload AS payload, e.at_ms AS at_ms ORDER BY e.at_ms LIMIT $limit",
                    {
                        "run_id": request.run_id,
                        "limit": request.offset + request.limit + 1,
                    },
                )
            except EngineResponseError as exc:
                raise EngineRefusal(exc.code) from exc
        return [str(row["payload"]) for row in rows]

    async def execution_graph(
        self, *, context: ExecutionContext, request: ExecutionGraphParams
    ) -> dict[str, Any]:
        """Caller-bound native plans and bounded prefixes, with no local store.

        The root and every producer-declared child are authorized through
        ``_owned`` before any payload read; a foreign child reads as absent.
        """
        bounds = GraphBounds.from_config(self._config)
        try:
            flat = await self._flat_graph(context, request)
            if flat is None:
                return unavailable_graph(request)
            seen = {request.run_id}
            snapshot = await self._nest(context, flat["snapshot"], 0, seen, bounds)
        except (ValueError, TypeError, KeyError, UnicodeError):
            return unavailable_graph(request)
        flat["snapshot"] = snapshot
        return flat

    async def _flat_graph(
        self, context: ExecutionContext, request: ExecutionGraphParams
    ) -> dict[str, Any] | None:
        """One owner-admitted run: plan, bounded prefix, plan recheck."""
        item = await self._owned(context, request.run_id, request.task_id)
        if item is None:
            return None
        first = await read_native_snapshot(context, request.run_id)
        topology = _current_topology(first, request.run_id)
        if topology is None:
            return None
        replay = RunEventsParams(
            run_id=request.run_id, task_id=request.task_id, limit=MAX_GRAPH_EVENTS
        )
        loaded = await self._page(context, replay, item)
        if loaded is None or loaded[1]["availability"] != "available":
            return None
        # The owner and native publication can change while history is collected.
        if await self._owned(context, request.run_id, request.task_id) is None:
            return None
        last = await read_native_snapshot(context, request.run_id)
        if (
            _current_topology(last, request.run_id) != topology
            or last["task_plan"] != first["task_plan"]
        ):
            return None
        return project_graph(request, topology, *loaded)

    async def _nest(
        self,
        context: ExecutionContext,
        snapshot: dict[str, Any],
        depth: int,
        seen: set[str],
        bounds: GraphBounds,
    ) -> dict[str, Any]:
        """Follow producer-declared spawns, each under its own binding."""
        spawns = [DeclaredSpawn.model_validate(item) for item in snapshot["spawns"]]
        if not spawns:
            return snapshot
        if depth >= bounds.max_depth:
            return nest_children(snapshot, [], bounds, "depth_bound")
        parts = []
        for spawn in spawns:
            if spawn.child_run_id in seen:
                raise ValueError("conflicting run identity")
            seen.add(spawn.child_run_id)
            child = await self._child_snapshot(context, spawn, depth + 1, seen, bounds)
            parts.append(ChildPart(spawn=spawn, depth=depth + 1, snapshot=child))
        return nest_children(snapshot, parts, bounds)

    async def _child_snapshot(
        self,
        context: ExecutionContext,
        spawn: DeclaredSpawn,
        depth: int,
        seen: set[str],
        bounds: GraphBounds,
    ) -> dict[str, Any] | None:
        child_request = ExecutionGraphParams(
            run_id=spawn.child_run_id,
            task_id=spawn.child_task_id,
            schema_version=GRAPH_SCHEMA,
        )
        try:
            flat = await self._flat_graph(context, child_request)
            if flat is None:
                return None
            return await self._nest(context, flat["snapshot"], depth, seen, bounds)
        except (ValueError, TypeError, KeyError, UnicodeError):
            return None

    async def metrics(
        self, *, context: ExecutionContext, request: RunMetricsParams
    ) -> dict[str, Any]:
        """Engine ``RunMetrics`` under the caller's claims; no local arithmetic.

        PIN-LAG: the pinned engine release lacks the method; the guard refuses
        ``UNAVAILABLE`` naming it until the re-pin.
        """
        graph = await caller_dispatch_graph(context)
        if "telemetry:read" not in context.caller.effective_scopes:
            raise OperationRefused(
                "SCOPE_REQUIRED", {"missing_scopes": ["telemetry:read"]}
            )
        body = {**request.model_dump(mode="json", exclude_none=True)}
        body["tenant"] = context.caller.tenant
        with client_scope(context.client, claim_values(context.caller.engine_claims)):
            try:
                answer = await context.client._send(
                    "RunMetrics", {"request": body}, graph
                )
            except EngineResponseError as exc:
                raise EngineRefusal(exc.code) from exc
        return dict(answer) if isinstance(answer, dict) else {}

    async def node(
        self, *, context: ExecutionContext, request: RunNodeParams
    ) -> dict[str, Any]:
        """A node read: owner admission first; interaction stays unavailable.

        A foreign or absent run answers exactly like an owned run without a
        producer-issued target binding. A trace id, step id or readable event
        never grants chat authority.
        """
        await self._owned(context, request.run_id, request.task_id)
        return {
            "schema_version": SCHEMA,
            "availability": "unavailable",
            "run_id": request.run_id,
            "node_id": request.node_id,
            "capabilities": unavailable_capabilities(),
        }

    async def _page(
        self,
        context: ExecutionContext,
        request: RunEventsParams,
        item: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        with use_session(context.caller.session):
            try:
                engine, _ = self._authority._engine()
                found, query = await asyncio.to_thread(
                    read_run_records,
                    engine,
                    item,
                    # A record without a number (usage, a tool call) is no event of a page.
                    "e.sequence >= 1",
                    "e.sequence AS sequence, e.event_id AS event_id, "
                    "e.event_type AS event_type ORDER BY e.sequence LIMIT $limit",
                    {"run_id": request.run_id, "limit": MAX_HISTORY_EVENTS + 1},
                )
                history = validate_history(found)
                if history is None or request.after > len(history):
                    return None
                rows = await _hydrate_page(query, request, len(history))
                if rows is None:
                    return None
            except EngineResponseError as exc:
                raise EngineRefusal(exc.code) from exc
        return rows, _reconcile_page(rows, history, request)


def _current_topology(raw: Any, run_id: str) -> tuple[str, dict[str, list[str]]] | None:
    current = project_current_plan(_project(raw), run_id=run_id, now=datetime.now(UTC))
    if current.availability != "available":
        return None
    try:
        return declared_topology(raw)
    except (ValueError, TypeError, KeyError):
        return None


async def _hydrate_page(
    query: Query, request: RunEventsParams, history_size: int
) -> list[dict[str, Any]] | None:
    rows: list[dict[str, Any]] = []
    raw_bytes = 0
    remaining = min(request.limit + 1, history_size - request.after)
    while remaining:
        batch_size = min(16, remaining)
        batch = await asyncio.to_thread(
            query,
            "e.sequence >= $first",
            "e.payload AS payload ORDER BY e.sequence LIMIT $limit",
            {
                "run_id": request.run_id,
                "first": request.after + len(rows) + 1,
                "limit": batch_size,
            },
        )
        if not isinstance(batch, list) or len(batch) != batch_size:
            return None
        batch_bytes = _batch_payload_size(batch, raw_bytes)
        if batch_bytes is None:
            return None
        raw_bytes = batch_bytes
        rows.extend(batch)
        remaining -= len(batch)
    return rows


def _batch_payload_size(batch: list[Any], size: int) -> int | None:
    for row in batch:
        payload = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(payload, str):
            return None
        size += len(payload.encode())
        if size > MAX_PAGE_BYTES:
            return None
    return size


def _reconcile_page(
    rows: list[dict[str, Any]], history: list[dict[str, Any]], request: RunEventsParams
) -> dict[str, Any]:
    page = project_page(rows, request)
    if page["availability"] != "available":
        return page
    expected = history[request.after : request.after + request.limit + 1]
    # Reject racing or inconsistent projections rather than claiming a cursor.
    if len(rows) != len(expected):
        return unavailable(request.run_id)
    for event, metadata in zip(page["events"], expected, strict=False):
        if (
            event["event_id"] != metadata["event_id"]
            or event["type"] != metadata["event_type"]
        ):
            return unavailable(request.run_id)
    page["terminal"] = page["terminal"] or bool(
        request.after and history[request.after - 1]["event_type"] in TERMINAL_KINDS
    )
    return page
