"""Probe collection through the fleet caller (ARBORA-OPS-R959.4)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.inventory.probes import collect_bundle
from arbora.inventory.records import digest_of
from arbora.inventory.refusal import InventoryRefused
from tests.inventory import _declared
from tests.inventory._world import (
    UUID_A,
    UUID_B,
    management_payload,
    membership_payload,
    system_payload,
)

HOSTS: list[dict[str, object]] = [
    {
        "name": "alpha",
        "addresses": ["alpha.example.org", "10.0.0.1"],
        "management_address": None,
        "credentials": {"ssh": "openbao://kv/a", "management": None},
    },
    {
        "name": "beta",
        "addresses": ["beta.example.org"],
        "management_address": "bmc-beta.example.org",
        "credentials": {"ssh": "openbao://kv/b", "management": "openbao://kv/bm"},
    },
]


class Fleet:
    def __init__(
        self, servers: set[str] | None = None, down: set[str] | None = None
    ) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.servers = (
            servers
            if servers is not None
            else {
                "tunnel-manager-mcp",
                "fan-manager-mcp",
                "container-manager-mcp",
            }
        )
        self.down = down or set()

    async def providers(self, capability: str) -> list[Any]:
        return await _declared.providers(self.servers, capability)

    async def call(
        self, server: str, tool: str, arguments: dict[str, Any], *, read_only: bool
    ) -> Any:
        self.calls.append((server, tool, arguments))
        if tool == "tm_system_get_hardware":
            host = arguments["remote_host"]
            if host in self.down:
                return {"data": system_payload(None, reachable=False)}
            return {
                "data": system_payload(UUID_A if host.startswith("alpha") else UUID_B)
            }
        if tool == "fan_manager_ipmi_inventory":
            return json.dumps(management_payload())
        return membership_payload()


def _now() -> str:
    return "2026-12-03T10:00:00.000Z"


async def _collect(
    fleet: Fleet,
    *,
    allow: bool = False,
    probes: tuple[str, ...] = ("system", "management", "orchestrator"),
) -> Any:
    return await collect_bundle(
        fleet, HOSTS, probes, allow, {"alpha": "active"}, _now, "sha256:" + "1" * 64
    )


@pytest.mark.spec("ARBORA-OPS-R959.4")
@pytest.mark.asyncio
async def test_probes_call_the_named_tools_with_the_named_arguments() -> None:
    fleet = Fleet()
    bundle = await _collect(fleet)
    assert fleet.calls == [
        (
            "tunnel-manager-mcp",
            "tm_system_get_hardware",
            {"remote_host": "alpha.example.org", "credential_ref": "openbao://kv/a"},
        ),
        (
            "tunnel-manager-mcp",
            "tm_system_get_hardware",
            {"remote_host": "beta.example.org", "credential_ref": "openbao://kv/b"},
        ),
        (
            "fan-manager-mcp",
            "fan_manager_ipmi_inventory",
            {"host": "bmc-beta.example.org", "credential_ref": "openbao://kv/bm"},
        ),
        ("container-manager-mcp", "cm_swarm_operations_membership", {}),
        ("container-manager-mcp", "cm_k8s_cluster_membership", {}),
    ]
    assert bundle.prior == {"alpha": "active"}
    assert all(p.digest == digest_of(p.payload) for p in bundle.probes)
    keys = [(p.kind, p.host or "", p.tool) for p in bundle.probes]
    assert keys == sorted(keys)


@pytest.mark.spec("ARBORA-OPS-R959.4")
@pytest.mark.asyncio
async def test_missing_capability_refuses_typed_before_any_call() -> None:
    fleet = Fleet(servers={"tunnel-manager-mcp", "fan-manager-mcp"})
    with pytest.raises(OperationRefused) as refused:
        await _collect(fleet)
    assert refused.value.code == "CAPABILITY_UNAVAILABLE"
    assert refused.value.details["capability"] == "cluster.swarm.membership"
    assert refused.value.details["reason"] == "NO_PROVIDER"
    assert "connector://resources" in refused.value.details["fix"]
    assert fleet.calls == []


@pytest.mark.spec("ARBORA-OPS-R959.4")
@pytest.mark.asyncio
async def test_unreachable_host_refuses_unless_allowed() -> None:
    with pytest.raises(InventoryRefused) as refused:
        await _collect(Fleet(down={"beta.example.org"}), probes=("system",))
    assert refused.value.code == "HOST_UNREACHABLE"
    assert refused.value.details == {"hosts": ["beta"]}
    bundle = await _collect(
        Fleet(down={"beta.example.org"}), allow=True, probes=("system",)
    )
    beta = next(p for p in bundle.probes if p.host == "beta")
    assert beta.payload == {"schema": "inventory-probe-system/v1", "reachable": False}


@pytest.mark.spec("ARBORA-OPS-R959.4")
@pytest.mark.asyncio
async def test_invalid_payload_refuses_probe_shape_invalid() -> None:
    class Bad(Fleet):
        async def call(
            self, server: str, tool: str, arguments: dict[str, Any], *, read_only: bool
        ) -> Any:
            return {
                "schema": "inventory-probe-system/v1",
                "reachable": True,
                "bogus": 1,
            }

    with pytest.raises(InventoryRefused) as refused:
        await _collect(Bad(), probes=("system",))
    assert refused.value.code == "PROBE_SHAPE_INVALID"
    assert refused.value.details["server"] == "tunnel-manager-mcp"
    assert refused.value.details["tool"] == "tm_system_get_hardware"
