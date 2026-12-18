"""Seed a tenant's default approval rules on its first start (ARBORA-OPS-R918.8)."""

from __future__ import annotations

import asyncio
from typing import Any

from arbora.api.invoke.approval_rules import seed_default_rules
from arbora.api.ops.engine_calls import send_on_client
from arbora.security.anonymous import session_context
from arbora.semantic_provisioning import bind_session_graph

__all__ = ["approval_seed_probe", "seed_approval_rules"]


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


def approval_seed_probe(seeded: dict[str, Any]) -> Any:
    """The ``approval_seed`` readiness check over one seed answer (ARBORA-OPS-R918.8.2).

    A seed the engine refused answers ``retry``: every gated plan would refuse until the
    next start seeds again, so the check reports ``unhealthy`` with ``approval_seed: retry``
    and a seed that never ran reports ``failed``; neither can pass as ready.
    """

    def probe(_session: Any = None) -> dict[str, Any]:
        if seeded.get("seeded") is True:
            detail = {
                "approval_seed": "seeded",
                "written": seeded.get("written", 0),
                "kept": seeded.get("kept", 0),
            }
            return {"name": "approval_seed", "status": "ok", "detail": detail}
        if "retry" not in seeded:  # an engine that owns no graphs seeds nothing
            return {
                "name": "approval_seed",
                "status": "not_configured",
                "reason": "the engine owns no graph to seed",
            }
        state = "retry" if seeded.get("retry") else "failed"
        return {
            "name": "approval_seed",
            "status": "unhealthy",
            "reason": "the default approval rules are not seeded",
            "detail": {"approval_seed": state},
        }

    return probe
