"""Provisioning sends the engine's own request shapes for the tenant graph (ARBORA-HOST-R045)."""

from __future__ import annotations

import pytest

from arbora.semantic_provisioning import TENANT_GRAPH_TYPE, ensure_tenant_graph
from tests import engine_wire


@pytest.mark.spec("ARBORA-HOST-R045")
async def test_the_tenant_graph_is_created_with_a_graph_type_the_engine_serves() -> (
    None
):
    from medulla.generated import models

    assert TENANT_GRAPH_TYPE in {kind.value for kind in models.GraphType}
    created: list[dict[str, object]] = []

    def create(params: dict[str, object]) -> None:
        created.append(params)

    client = engine_wire.WireClient(
        {"ListGraphs": lambda _p: [], "CreateGraph": create}
    )
    assert await ensure_tenant_graph(client, "graph:tenant-one") is True
    assert created == [
        {"graph_name": "graph:tenant-one", "graph_type": TENANT_GRAPH_TYPE}
    ]
