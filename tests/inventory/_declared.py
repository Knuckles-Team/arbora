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
        {"id": "cluster.swarm.membership", "tool": "cm_swarm_operations_membership"},
        {"id": "cluster.k8s.membership", "tool": "cm_k8s_cluster_membership"},
        {
            "id": "workload.scale.deployment",
            "tool": "k8s_scale_deployment",
            "arguments": {"cluster": "context"},
        },
        {
            "id": "workload.scale.statefulset",
            "tool": "k8s_scale_statefulset",
            "arguments": {"cluster": "context"},
        },
        {
            "id": "workload.rollback",
            "tool": "k8s_rollout_undo",
            "fixed": {"resource_type": "deployment"},
            "arguments": {"cluster": "context"},
        },
    ],
}


#: The parameters the connector's live tool list serves for each declared tool.
SERVED: dict[str, frozenset[str]] = {
    "k8s_scale_deployment": frozenset({"context", "name", "namespace", "replicas"}),
    "k8s_scale_statefulset": frozenset({"context", "name", "namespace", "replicas"}),
    "k8s_rollout_undo": frozenset(
        {"context", "name", "namespace", "resource_type", "revision"}
    ),
    "tm_system_get_hardware": frozenset({"credential_ref", "remote_host", "username"}),
    "fan_manager_ipmi_inventory": frozenset({"credential_ref", "host"}),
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
