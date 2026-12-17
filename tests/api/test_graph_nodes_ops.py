"""Graph node reads name the source connector (ARBORA-OPS-R970)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import graph_limits
from tests.api._engine_double import patch_engine_send


def _ops() -> dict[str, Any]:
    return {op.id: op for op in graph_limits.operations()}


@pytest.mark.spec("ARBORA-OPS-R970")
@pytest.mark.asyncio
async def test_nodes_carry_provenance_source_and_stats_group_by_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []
    nodes = [
        ("n1", {"provenance": {"server": "arr-mcp"}}),
        ("n2", {"provenance": {"server": "arr-mcp"}}),
        ("n3", {"name": "no provenance"}),
        ("n4", {"provenance": {"server": ""}}),
    ]
    stats: dict[str, Any] = {
        "node_count": 9,
        "by_source": [
            {"source": "b-mcp", "node_count": 3},
            {"source": "arr-mcp", "node_count": 3},
            {"source": "kafka-mcp", "node_count": 5},
            {"source": None, "node_count": 99},
        ],
    }

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        sent.append((method, params))
        return stats if method == graph_limits.STATS_METHOD else nodes

    patch_engine_send(monkeypatch, send)
    context = SimpleNamespace()
    page = (
        await graph_limits.handle_graph_nodes_list(
            context, {"label": "Issue", "limit": 3}, _ops()["graph.nodes.list"]
        )
    )["value"]
    assert sent[0] == ("GetNodesByLabel", {"label": "Issue", "limit": 4})
    assert [(n["id"], n["source"]) for n in page["nodes"]] == [
        ("n1", "arr-mcp"),
        ("n2", "arr-mcp"),
        ("n3", None),
    ]
    assert page["nodes"][0]["label"] == "Issue" and page["next_cursor"] == "n3"
    last = (
        await graph_limits.handle_graph_nodes_list(
            context,
            {"label": "Issue", "limit": 10, "cursor": "n3"},
            _ops()["graph.nodes.list"],
        )
    )["value"]
    assert sent[1][1]["after"] == "n3" and last["next_cursor"] is None

    served = (
        await graph_limits.handle_graph_stats_read(
            context, {}, _ops()["graph.stats.read"]
        )
    )["value"]
    # Ordered by count descending then source; nodes with no source are not listed.
    assert served == {
        "node_count": 9,
        "by_source": [
            {"source": "kafka-mcp", "node_count": 5},
            {"source": "arr-mcp", "node_count": 3},
            {"source": "b-mcp", "node_count": 3},
        ],
    }
    stats["node_count"] = -1
    with pytest.raises(OperationRefused) as bad:
        await graph_limits.handle_graph_stats_read(
            context, {}, _ops()["graph.stats.read"]
        )
    assert bad.value.code == "UNAVAILABLE"
    for op_id in ("graph.nodes.list", "graph.stats.read"):
        assert _ops()[op_id].scopes == frozenset({"kg:read"})
    # The pinned engine does not declare the statistics method yet.
    monkeypatch.undo()
    with pytest.raises(OperationRefused) as pinned:
        await graph_limits.handle_graph_stats_read(
            SimpleNamespace(), {}, _ops()["graph.stats.read"]
        )
    assert pinned.value.code == "UNAVAILABLE"
