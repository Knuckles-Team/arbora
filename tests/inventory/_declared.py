"""What the three probe connectors declare at ``connector://resources`` (test data).

Product code names none of them: it asks for a capability and the declaration
answers (ARBORA-FLEET-R121). A connector must add exactly these entries.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.capability_binding import (
    Binding,
    CapabilityBinder,
    CapabilityUnavailable,
)
from arbora.fleet.declarations import Declarations

SYSTEM = "tunnel-manager-mcp"
MANAGEMENT = "fan-manager-mcp"
ORCHESTRATOR = "container-manager-mcp"

DECLARED: dict[str, list[dict[str, Any]]] = {
    SYSTEM: [
        {
            "id": "host.hardware",
            "tool": "tm_system_get_hardware",
            "arguments": {"address": "remote_host"},
        }
    ],
    MANAGEMENT: [
        {
            "id": "host.management_inventory",
            "tool": "fan_manager_ipmi_inventory",
            "arguments": {"address": "host"},
        }
    ],
    ORCHESTRATOR: [
        {
            "id": "cluster.swarm.membership",
            "tool": "cm_swarm_operations",
            "fixed": {"action": "membership"},
        },
        {
            "id": "cluster.k8s.membership",
            "tool": "cm_k8s_cluster",
            "fixed": {"action": "membership"},
        },
        {
            "id": "workload.scale.deployment",
            "tool": "cm_multi_context",
            "fixed": {"action": "scale_deployment"},
            "arguments": {"cluster": "context"},
        },
        {
            "id": "workload.scale.statefulset",
            "tool": "cm_k8s_workloads",
            "fixed": {"action": "scale_statefulset"},
            "ignore": ["cluster"],
        },
        {
            "id": "workload.rollback",
            "tool": "cm_k8s_workloads",
            "fixed": {"action": "rollout_undo", "resource_type": "deployment"},
            "arguments": {"name": "resource_name"},
            "ignore": ["cluster"],
        },
    ],
}


def declarations(servers: Iterable[str] | None = None) -> Declarations:
    """The captured, admitted declarations of ``servers`` (all three by default)."""
    held = Declarations()
    for server in DECLARED if servers is None else servers:
        held.remember(server, {"capabilities": DECLARED[server]})
        held.remember_deployed(server, DeployedPack(1, "a" * 64, {}))
    return held


async def providers(servers: Iterable[str] | None, capability: str) -> list[Binding]:
    """What ``FleetCaller.providers`` answers over those servers."""
    try:
        return await CapabilityBinder(declarations(servers)).ordered(capability)
    except CapabilityUnavailable as unavailable:
        raise OperationRefused(unavailable.code, unavailable.details) from None
