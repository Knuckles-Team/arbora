"""The inventory-operations test estate: hosts file, probe payloads, bundles."""

from __future__ import annotations

import hashlib
from typing import Any

from arbora.inventory.records import digest_of
from arbora.inventory.snapshot import InventoryBundle, ProbeRecord

TENANT = "tenant-a"
COLLECTED_AT = "2026-12-03T10:00:00.000Z"
UUID_A = "123e4567-e89b-12d3-a456-426614174000"
UUID_B = "223e4567-e89b-12d3-a456-426614174000"

HOSTS_YAML = f"""\
schema: hosts/v1
hosts:
  - name: beta
    addresses: [beta.example.org, 10.0.0.2]
    management_address: bmc-beta.example.org
    roles: [worker]
    groups: [rack-b]
    credentials:
      ssh: openbao://kv/hosts/beta/ssh
      management: openbao://kv/hosts/beta/bmc
    identity:
      system_uuid: {UUID_B}
  - name: alpha
    addresses: [alpha.example.org, 10.0.0.1]
    roles: [control, worker]
    groups: [rack-a]
    credentials:
      ssh: openbao://kv/hosts/alpha/ssh
    identity:
      system_uuid: {UUID_A}
"""

#: The hosts digest the estate bundles carry: the sha256 of the file's text,
#: the one the ``machine_hosts_digest`` double of ``_doubles`` computes.
HOSTS_DIGEST = "sha256:" + hashlib.sha256(HOSTS_YAML.encode()).hexdigest()


def system_payload(uuid: str | None, *, reachable: bool = True) -> dict[str, Any]:
    if not reachable:
        return {"schema": "inventory-probe-system/v1", "reachable": False}
    return {
        "schema": "inventory-probe-system/v1",
        "reachable": True,
        "system": {"uuid": uuid, "serial": None, "manufacturer": "Acme", "model": "R1"},
        "os": {
            "name": "Linux",
            "version": "6",
            "kernel": "6.8",
            "architecture": "x86_64",
        },
        "processors": [{"socket": 0, "model": "X", "cores": 8, "threads": 16}],
        "memory_modules": [
            {"slot": "A1", "size_bytes": 17179869184, "serial": None, "model": None}
        ],
        "memory_total_bytes": 17179869184,
        "storage_devices": [
            {
                "name": "sda",
                "model": None,
                "serial": "S1",
                "size_bytes": 1000,
                "used_bytes": 250,
                "medium": "ssd",
            }
        ],
        "network_interfaces": [
            {
                "name": "eth0",
                "mac": "aa:bb:cc:dd:ee:01",
                "speed_megabits": 1000,
                "link": "up",
            },
            {
                "name": "eth1",
                "mac": "aa:bb:cc:dd:ee:02",
                "speed_megabits": 1000,
                "link": "up",
            },
        ],
        "network_bonds": [
            {"name": "bond0", "mode": "802.3ad", "members": ["eth0", "eth1"]}
        ],
        "accelerators": [],
        "load1m": 0.5,
    }


def management_payload() -> dict[str, Any]:
    return {
        "schema": "inventory-probe-management/v1",
        "reachable": True,
        "controller": {
            "id": "aa:bb:cc:dd:ee:09",
            "address": "10.0.1.2",
            "firmware_version": "1.2",
            "model": None,
        },
        "power": "on",
        "thermal_critical": False,
        "sensors": {
            "fans": [{"rpm": 4200}, {"rpm": 4300}],
            "temperatures": [{"celsius": 41}, {"celsius": 55}],
        },
    }


def membership_payload(
    *, availability: str = "active", workloads: int = 3
) -> dict[str, Any]:
    return {
        "schema": "inventory-probe-membership/v1",
        "orchestrator": "kubernetes",
        "configured": True,
        "nodes": [
            {
                "name": "alpha",
                "addresses": ["10.0.0.1"],
                "system_uuid": UUID_A,
                "ready": True,
                "availability": availability,
                "workload_count": workloads,
                "disk_pressure": False,
                "memory_pressure": False,
            }
        ],
    }


def probe(
    kind: str, host: str | None, server: str, tool: str, payload: dict[str, Any]
) -> ProbeRecord:
    return ProbeRecord.model_validate(
        {
            "kind": kind,
            "host": host,
            "connector": server,
            "tool": tool,
            "payload": payload,
            "digest": digest_of(payload),
        }
    )


def bundle(
    hosts_digest: str,
    *,
    prior: dict[str, str] | None = None,
    membership: dict[str, Any] | None = None,
) -> InventoryBundle:
    probes = [
        probe(
            "system",
            "alpha",
            "tunnel-manager-mcp",
            "tm_system_get_hardware",
            system_payload(UUID_A),
        ),
        probe(
            "system",
            "beta",
            "tunnel-manager-mcp",
            "tm_system_get_hardware",
            system_payload(UUID_B),
        ),
        probe(
            "management",
            "beta",
            "fan-manager-mcp",
            "fan_manager_ipmi_inventory",
            management_payload(),
        ),
        probe(
            "orchestrator",
            None,
            "container-manager-mcp",
            "cm_k8s_cluster_membership",
            membership or membership_payload(),
        ),
    ]
    return InventoryBundle(
        collected_at=COLLECTED_AT,
        hosts_digest=hosts_digest,
        prior=prior or {},
        probes=tuple(probes),
    )
