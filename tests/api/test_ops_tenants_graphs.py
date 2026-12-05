"""Tenant graph listing and per-module counts over the engine catalog (ARBORA-OPS-R964, R965)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import tenant_graphs

OPS = {op.id: op for op in tenant_graphs.operations()}
LISTING = [
    {"name": "tenant-b", "type": "Agent", "materialization": "partial", "valid": True},
    {
        "name": "__commons__",
        "type": "Commons",
        "materialization": "complete",
        "valid": True,
    },
    {"name": "tenant-a", "type": "Agent", "materialization": "complete", "valid": True},
    {"name": "tenant-c", "type": "Agent", "materialization": "failed", "valid": False},
]
CLASSES = {
    "terms": [
        {"iri": "urn:c:Person", "source_id": "core"},
        {"iri": "urn:c:Invoice", "source_id": "finance"},
    ],
    "next_cursor": None,
}
COUNTS = {
    "node_count": 11,
    "by_class": [
        {"class": "urn:c:Person", "node_count": 4},
        {"class": "urn:c:Invoice", "node_count": 5},
        {"class": "urn:c:Unknown", "node_count": 2},
    ],
}


def _context(sent: list[Any]) -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant-a"),
        services={"tenant_graph_store": tenant_graphs.EngineTenantGraphStore()},
        sent=sent,
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    sent: list[Any] = []

    async def send(context: Any, method: str, params: dict[str, Any]) -> Any:
        sent.append((method, None))
        return LISTING

    async def send_on(
        context: Any, method: str, params: dict[str, Any], graph: str
    ) -> Any:
        sent.append((method, graph))
        return COUNTS if method == tenant_graphs.COUNT_METHOD else CLASSES

    monkeypatch.setattr(tenant_graphs, "engine_send", send)
    monkeypatch.setattr(tenant_graphs, "engine_send_on", send_on)
    return sent


@pytest.mark.spec("ARBORA-OPS-R964")
@pytest.mark.asyncio
async def test_graphs_list_serves_iri_lifecycle_provisioning_objective_and_commons(
    engine: list[Any],
) -> None:
    context = _context(engine)
    first = (
        await tenant_graphs.handle_tenants_graphs_list(
            context, {"limit": 2}, OPS["tenants.graphs.list"]
        )
    )["value"]
    assert [g["graph_iri"] for g in first["graphs"]] == ["__commons__", "tenant-a"]
    assert first["next_cursor"] == "tenant-a"
    commons, active = first["graphs"]
    assert commons["commons"] is True and active["commons"] is False
    assert active["lifecycle"] == "active" and active["provisioning"] is None
    assert active["objective_state"] == "unknown" and active["host_machine_ids"] == []
    rest = (
        await tenant_graphs.handle_tenants_graphs_list(
            context, {"limit": 5, "cursor": "tenant-a"}, OPS["tenants.graphs.list"]
        )
    )["value"]
    assert rest["next_cursor"] is None
    partial, suspended = rest["graphs"]
    assert partial["lifecycle"] == "provisioning"
    assert partial["provisioning"] == {"steps_done": 1, "steps_total": 2}
    assert suspended["lifecycle"] == "suspended"
    assert OPS["tenants.graphs.list"].scopes == {"kg:read"}


@pytest.mark.spec("ARBORA-OPS-R965")
@pytest.mark.asyncio
async def test_modules_group_class_counts_by_owning_module_and_hide_foreign_graphs(
    engine: list[Any],
) -> None:
    context = _context(engine)
    got = (
        await tenant_graphs.handle_tenants_graphs_modules(
            context, {"graph_iri": "tenant-a"}, OPS["tenants.graphs.modules"]
        )
    )["value"]
    assert got == {
        "graph_iri": "tenant-a",
        "node_count": 11,
        "modules": [
            {"module": "finance", "node_count": 5},
            {"module": "core", "node_count": 4},
            {"module": "unclassified", "node_count": 2},
        ],
    }
    assert ("NodeCountBySource", "tenant-a") in engine
    with pytest.raises(OperationRefused) as hidden:
        await tenant_graphs.handle_tenants_graphs_modules(
            context, {"graph_iri": "not-listed"}, OPS["tenants.graphs.modules"]
        )
    assert hidden.value.code == "NOT_FOUND"
    assert not any(graph == "not-listed" for _, graph in engine)


@pytest.mark.spec("ARBORA-OPS-R964")
@pytest.mark.asyncio
async def test_an_unbound_store_refuses_unavailable() -> None:
    context = SimpleNamespace(caller=SimpleNamespace(tenant="t"), services={})
    with pytest.raises(OperationRefused) as refused:
        await tenant_graphs.handle_tenants_graphs_list(
            context, {}, OPS["tenants.graphs.list"]
        )
    assert refused.value.code == "UNAVAILABLE"
