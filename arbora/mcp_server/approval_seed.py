"""Seed a tenant's default approval rules on its first start (ARBORA-OPS-R918.8)."""

from __future__ import annotations

import asyncio
from typing import Any

from arbora.api.invoke.approval_rules import seed_default_rules
from arbora.api.ops.engine_calls import send_on_client
from arbora.security.anonymous import session_context
from arbora.semantic_provisioning import bind_session_graph

__all__ = ["seed_approval_rules"]


async def _seed(engine: Any, session: Any, operations: Any) -> dict[str, Any]:
    compute = getattr(engine, "graph_compute", None)
    if compute is None:  # lightweight/non-native engines own no graphs
        return {"seeded": False, "written": 0, "kept": 0}
    graph = str(session.graph)
    client = compute.for_graph(graph).async_client

    async def send(method: str, params: dict[str, Any]) -> Any:
        return await send_on_client(client, method, params, graph, key=None)

    with bind_session_graph(graph):
        return await seed_default_rules(
            send, str(session_context(session)["tenant"]), operations
        )


def seed_approval_rules(engine: Any, session: Any, invocation: Any) -> dict[str, Any]:
    """Seed once, idempotently, under the process session; never overwrites an operator."""
    services = getattr(invocation, "services", None)
    operations = getattr(services, "registry", None) or ()
    return asyncio.run(_seed(engine, session, operations))
