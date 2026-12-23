"""Provisioning sends the engine's own request shapes for the tenant graph (ARBORA-HOST-R045)."""

from __future__ import annotations

import pytest

from arbora.semantic_provisioning import (
    TENANT_GRAPH_TYPE,
    SemanticProvisioningError,
    ensure_tenant_graph,
    session_graph_type,
)
from tests import engine_wire


@pytest.mark.spec("ARBORA-HOST-R045")
async def test_the_tenant_graph_is_created_with_a_graph_type_the_engine_serves() -> (
    None
):
    from medulla.generated import models

    assert TENANT_GRAPH_TYPE == models.GraphType.TENANT.value
    assert session_graph_type("graph:tenant-one") == TENANT_GRAPH_TYPE
    assert session_graph_type("__commons__") == models.GraphType.COMMONS.value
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


def _listing(kind: str) -> dict[str, object]:
    return {
        "name": "graph:tenant-one",
        "type": kind,
        "valid": True,
        "index_manifests": [],
    }


# spec: ARBORA-HOST-R045
@pytest.mark.spec("ARBORA-HOST-R045")
async def test_an_existing_graph_of_another_type_stops_the_start() -> None:
    """The engine would refuse each person of the tenant there, without the reason."""
    old = engine_wire.WireClient({"ListGraphs": lambda _p: [_listing("Team")]})
    with pytest.raises(SemanticProvisioningError, match="'Team'.*'Tenant'"):
        await ensure_tenant_graph(old, "graph:tenant-one")

    right = engine_wire.WireClient({"ListGraphs": lambda _p: [_listing("Tenant")]})
    assert await ensure_tenant_graph(right, "graph:tenant-one") is False
