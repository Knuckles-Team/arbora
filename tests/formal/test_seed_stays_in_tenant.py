"""Theorem approvals/seed_stays_in_tenant against the current model (ARBORA-OPS-R992.2)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.invoke.approval_rules import TenantSeeder
from arbora.api.ops.registry_factory import get_registry
from tests.api.test_single_person_approvals import Graph

pytestmark = pytest.mark.spec("ARBORA-OPS-R992.2")


def test_the_theorem_checks_against_the_current_model() -> None:
    """Every node a seed of tenant t creates carries t in its id and properties."""
    graph = Graph()
    tenants = ("t1", "t22", "t1:sub")

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        return await graph.send(method, params)

    async def run() -> None:
        seeder = TenantSeeder(send, list(get_registry()))
        for tenant in tenants:
            before = {key: dict(value) for key, value in graph.nodes.items()}
            await seeder(tenant)
            created = {k: v for k, v in graph.nodes.items() if k not in before}
            assert created
            for key, node in created.items():
                assert node["tenant"] == tenant
                assert f":{tenant}:" in key or key.endswith(f":{tenant}")
            # No event of this tenant's seed changed a node it did not create.
            assert all(graph.nodes[key] == value for key, value in before.items())

    asyncio.run(run())
