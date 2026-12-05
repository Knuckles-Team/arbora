"""Owner-published live graph limits (ARBORA-OPS-R062.6).

The engine reads its own configuration and answers the commit-to-visible,
frame and layout limits with their profile and contract revisions and the
workload they were measured under. Arbora forwards them after checking that
each limit is positive and finite; it defaults nothing and stores nothing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from pydantic import Field, ValidationError, field_validator

from arbora.api.ops import _common
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import OpSpec

#: The engine method that publishes the limits (MEDULLA FOR ARBORA, see the gaps ledger).
LIMITS_METHOD = "GraphLiveLimits"


class GraphLimitsParams(_common.Params):
    pass


class GraphLiveLimits(_common.Params):
    profile_revision: int = Field(gt=0, strict=True)
    contract_revision: str = Field(min_length=1, max_length=128)
    workload: str = Field(min_length=1, max_length=512)
    commit_to_visible_p95_ms: float = Field(gt=0)
    frame_p95_ms: float = Field(gt=0)
    layout_settle_ms: float = Field(gt=0)

    @field_validator(
        "commit_to_visible_p95_ms", "frame_p95_ms", "layout_settle_ms", mode="before"
    )
    @classmethod
    def _finite_number(cls, value: Any) -> float:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("limit must be a finite number")
        return float(value)


class GraphLimitsResult(_common.Params):
    value: GraphLiveLimits


async def handle_graph_limits_read(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Forward the engine's live graph limits, or refuse as unavailable."""
    answer = await engine_send(context, LIMITS_METHOD, {})
    try:
        limits = GraphLiveLimits.model_validate(answer)
    except ValidationError:
        raise unavailable("engine live graph limits are missing or invalid") from None
    return {"value": limits.model_dump(mode="json")}


#: The engine's per-source node statistics method, specified by
#: MEDULLA-FEDERATED-QUERY-R755 (ARBORA-OPS-R970). The pinned engine does not declare it yet,
#: so ``graph.stats.read`` refuses ``UNAVAILABLE`` until that row is released.
STATS_METHOD = "NodeCountBySource"
_PROVENANCE_KEYS = ("server", "source", "connector")


class GraphNodesListParams(_common.Params):
    label: str = Field(min_length=1, max_length=256)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)
    limit: int = Field(default=50, ge=1, le=200)


class GraphNodeRow(_common.Params):
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    #: The connector server key recorded in the node's provenance, or null.
    source: str | None = None


class GraphNodesPage(_common.Params):
    nodes: list[GraphNodeRow]
    next_cursor: str | None = None


class GraphNodesResult(_common.Params):
    value: GraphNodesPage


class GraphStatsParams(_common.Params):
    pass


class SourceCount(_common.Params):
    source: str = Field(min_length=1, max_length=256)
    node_count: int = Field(ge=0, strict=True)


class GraphStats(_common.Params):
    node_count: int = Field(ge=0, strict=True)
    by_source: list[SourceCount]


class GraphStatsResult(_common.Params):
    value: GraphStats


def _source_of(properties: Mapping[str, Any]) -> str | None:
    """The connector server key of a node's provenance, or null when it names none."""
    provenance = properties.get("provenance")
    if isinstance(provenance, Mapping):
        for key in _PROVENANCE_KEYS:
            value = provenance.get(key)
            if isinstance(value, str) and value:
                return value
    flat = properties.get("source_server")
    return flat if isinstance(flat, str) and flat else None


async def handle_graph_nodes_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One page of the nodes of a label, each with its provenance source."""
    from arbora.api.ops.engine_calls import node_rows

    limit = params.get("limit", 50)
    request: dict[str, Any] = {"label": params["label"], "limit": limit + 1}
    if params.get("cursor"):
        request["after"] = params["cursor"]
    rows = node_rows(await engine_send(context, "GetNodesByLabel", request))
    more = len(rows) > limit
    page = rows[:limit]
    nodes = [
        {"id": node_id, "label": params["label"], "source": _source_of(props)}
        for node_id, props in page
    ]
    return {"value": {"nodes": nodes, "next_cursor": page[-1][0] if more else None}}


async def handle_graph_stats_read(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The engine's node statistics grouped by source, ordered by count then source."""
    answer = await engine_send(context, STATS_METHOD, {})
    try:
        stats = GraphStats.model_validate(
            {
                "node_count": answer["node_count"],
                "by_source": [
                    row
                    for row in answer["by_source"]
                    if isinstance(row, Mapping) and row.get("source")
                ],
            }
        )
    except (ValidationError, KeyError, TypeError):
        raise unavailable("engine graph statistics are missing or invalid") from None
    ordered = sorted(stats.by_source, key=lambda row: (-row.node_count, row.source))
    return {
        "value": {
            "node_count": stats.node_count,
            "by_source": [row.model_dump() for row in ordered],
        }
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        _common.build_tenant_read_op(
            op_id="graph.nodes.list",
            summary="List the nodes of a label with the connector each came from",
            examples=("list the graph nodes of this label",),
            params=GraphNodesListParams,
            result=GraphNodesResult,
            handler="arbora.api.ops.graph_limits.handle_graph_nodes_list",
            scope="kg:read",
        ),
        _common.build_tenant_read_op(
            op_id="graph.stats.read",
            summary="Tally the graph nodes per originating connector",
            examples=("tally the nodes per originating connector",),
            params=GraphStatsParams,
            result=GraphStatsResult,
            handler="arbora.api.ops.graph_limits.handle_graph_stats_read",
            scope="kg:read",
        ),
        _common.build_tenant_read_op(
            op_id="graph.limits.read",
            summary="Show the owner's live graph latency and layout limits",
            examples=("show the live graph limits",),
            params=GraphLimitsParams,
            result=GraphLimitsResult,
            handler="arbora.api.ops.graph_limits.handle_graph_limits_read",
            scope="kg:read",
        ),
    )


specs = operations

__all__ = [
    "GraphLimitsParams",
    "GraphLimitsResult",
    "GraphLiveLimits",
    "handle_graph_limits_read",
    "handle_graph_nodes_list",
    "handle_graph_stats_read",
    "operations",
    "specs",
]
