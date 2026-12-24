"""Probe collection through ``fleet.call`` (ARBORA-OPS-R959.4)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arbora.core.capability_binding import Binding
from arbora.inventory.records import digest_of
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle, ProbeRecord, sorted_probes

logger = logging.getLogger(__name__)
#: The capabilities a probe asks the fleet for (ARBORA-FLEET-R121). Core code names no
#: connector: the connector that declares one serves it. The core argument names are
#: ``address`` and ``credential_ref``; the declaration maps them onto the tool's own.
SYSTEM_CAPABILITY = "host.hardware"
MANAGEMENT_CAPABILITY = "host.management_inventory"
ORCHESTRATOR_CAPABILITIES = ("cluster.swarm.membership", "cluster.k8s.membership")

__all__ = [
    "ManagementProbe",
    "MembershipProbe",
    "SystemProbe",
    "collect_bundle",
    "payload_model",
]


class _Probe(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class _Reach(_Probe):
    reachable: bool = True


class SystemIdentity(_Probe):
    uuid: str | None = None
    serial: str | None = None
    manufacturer: str | None = None
    model: str | None = None


class OsInfo(_Probe):
    name: str = ""
    version: str = ""
    kernel: str = ""
    architecture: str = ""


class Processor(_Probe):
    socket: int
    model: str = ""
    cores: int = 0
    threads: int = 0


class MemoryModule(_Probe):
    slot: str
    size_bytes: int
    serial: str | None = None
    model: str | None = None


class StorageDevice(_Probe):
    name: str
    model: str | None = None
    serial: str | None = None
    size_bytes: int
    #: Used bytes, for the pressure observation (ARBORA-OPS-R959.13).
    used_bytes: int | None = None
    medium: Literal["hdd", "ssd", "nvme", "other"]


class NetworkInterface(_Probe):
    name: str
    mac: str | None = None
    speed_megabits: int | None = None
    link: Literal["up", "down", "unknown"]


class NetworkBond(_Probe):
    name: str
    mode: str
    members: tuple[str, ...]


class Accelerator(_Probe):
    kind: Literal["gpu", "fpga", "tpu", "dpu", "other"]
    model: str = ""
    memory_bytes: int | None = None
    serial: str | None = None
    pci_address: str | None = None


class SystemProbe(_Reach):
    schema_: Literal["inventory-probe-system/v1"] = Field(alias="schema")
    system: SystemIdentity = SystemIdentity()
    os: OsInfo = OsInfo()
    processors: tuple[Processor, ...] = ()
    memory_modules: tuple[MemoryModule, ...] = ()
    memory_total_bytes: int = 0
    storage_devices: tuple[StorageDevice, ...] = ()
    network_interfaces: tuple[NetworkInterface, ...] = ()
    network_bonds: tuple[NetworkBond, ...] = ()
    accelerators: tuple[Accelerator, ...] = ()
    #: The one-minute load, for the pressure observation (ARBORA-OPS-R959.13).
    load1m: float | None = None


class Controller(_Probe):
    id: str | None = None
    address: str | None = None
    firmware_version: str | None = None
    model: str | None = None


class Fan(_Probe):
    rpm: int | None = None


class Temperature(_Probe):
    celsius: float | None = None


class Sensors(_Probe):
    fans: tuple[Fan, ...] = ()
    temperatures: tuple[Temperature, ...] = ()


class ManagementProbe(_Reach):
    schema_: Literal["inventory-probe-management/v1"] = Field(alias="schema")
    controller: Controller = Controller()
    power: Literal["on", "off", "unknown"] = "unknown"
    thermal_critical: bool = False
    sensors: Sensors = Sensors()


class Node(_Probe):
    name: str
    addresses: tuple[str, ...] = ()
    system_uuid: str | None = None
    ready: bool
    availability: Literal["active", "drain", "pause", "cordoned"]
    workload_count: int = 0
    disk_pressure: bool = False
    memory_pressure: bool = False


class MembershipProbe(_Probe):
    schema_: Literal["inventory-probe-membership/v1"] = Field(alias="schema")
    orchestrator: Literal["swarm", "kubernetes"]
    configured: bool
    nodes: tuple[Node, ...] = ()


_MODELS: Mapping[str, type[BaseModel]] = MappingProxyType(
    {
        "system": SystemProbe,
        "management": ManagementProbe,
        "orchestrator": MembershipProbe,
    }
)


_SCHEMAS: Mapping[str, str] = MappingProxyType(
    {
        "system": "inventory-probe-system/v1",
        "management": "inventory-probe-management/v1",
        "orchestrator": "inventory-probe-membership/v1",
    }
)


def payload_model(kind: str) -> type[BaseModel]:
    return _MODELS[kind]


class Fleet(Protocol):
    async def call(
        self, server: str, tool: str, arguments: dict[str, Any], *, read_only: bool
    ) -> Any: ...

    async def providers(self, capability: str) -> list[Binding]: ...


def _data(result: Any) -> dict[str, Any]:
    """The tool result object, or its ``data`` object when ``data`` is an object."""
    if isinstance(result, str):
        result = json.loads(result)
    if isinstance(result, Mapping):
        inner = result.get("data")
        if isinstance(inner, Mapping):
            return dict(inner)
        return dict(result)
    raise ValueError("not an object")


def _kind(kind: str) -> Literal["system", "management", "orchestrator"]:
    if kind == "system":
        return "system"
    if kind == "management":
        return "management"
    return "orchestrator"


async def _probe(
    fleet: Fleet,
    kind: str,
    host: str | None,
    binding: Binding,
    arguments: dict[str, Any],
) -> ProbeRecord | None:
    server, tool = binding.server, binding.tool
    try:
        payload = _data(
            await fleet.call(
                server, tool, binding.call_arguments(arguments), read_only=True
            )
        )
    except Exception as failed:
        if isinstance(getattr(failed, "code", None), str):
            raise  # a typed refusal (scope, gateway) is not a transport failure
        payload = {"schema": _SCHEMAS[kind], "reachable": False}
        logger.warning("probe call failed: %s %s", server, tool, exc_info=True)
    try:
        model = _MODELS[kind].model_validate(payload)
    except ValidationError as invalid:
        raise InventoryRefused(
            "PROBE_SHAPE_INVALID",
            {
                "server": server,
                "tool": tool,
                "reason": str(invalid.errors()[0]["type"]),
            },
        ) from invalid
    if kind == "orchestrator" and not getattr(model, "configured", True):
        return None
    return ProbeRecord(
        kind=_kind(kind),
        host=host,
        connector=server,
        tool=tool,
        payload=payload,
        digest=digest_of(payload),
    )


_PROBE_CAPABILITIES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "system": (SYSTEM_CAPABILITY,),
        "management": (MANAGEMENT_CAPABILITY,),
        "orchestrator": ORCHESTRATOR_CAPABILITIES,
    }
)


async def _bind_probes(fleet: Fleet, wanted: set[str]) -> dict[str, Binding]:
    """Every selected kind's capability is provided before any call is made.

    A capability nobody declares is the typed ``CAPABILITY_UNAVAILABLE``.
    """
    bound: dict[str, Binding] = {}
    for kind in sorted(wanted):
        for capability in _PROBE_CAPABILITIES[kind]:
            bound[capability] = (await fleet.providers(capability))[0]
    return bound


async def _host_probes(
    fleet: Fleet,
    host: Mapping[str, Any],
    wanted: set[str],
    bound: Mapping[str, Binding],
) -> list[ProbeRecord | None]:
    """The host's own system and management probes, each only when its inputs exist."""
    name = host["name"]
    creds = host.get("credentials") or {}
    found: list[ProbeRecord | None] = []
    if "system" in wanted and creds.get("ssh"):
        found.append(
            await _probe(
                fleet,
                "system",
                name,
                bound[SYSTEM_CAPABILITY],
                {"address": host["addresses"][0], "credential_ref": creds["ssh"]},
            )
        )
    if (
        "management" in wanted
        and host.get("management_address")
        and creds.get("management")
    ):
        found.append(
            await _probe(
                fleet,
                "management",
                name,
                bound[MANAGEMENT_CAPABILITY],
                {
                    "address": host["management_address"],
                    "credential_ref": creds["management"],
                },
            )
        )
    return found


async def _orchestrator_records(
    fleet: Fleet, bound: Mapping[str, Binding]
) -> list[ProbeRecord]:
    """The cluster-level membership probes, once each."""
    records: list[ProbeRecord] = []
    for capability in ORCHESTRATOR_CAPABILITIES:
        record = await _probe(fleet, "orchestrator", None, bound[capability], {})
        if record is not None:
            records.append(record)
    return records


async def collect_bundle(
    fleet: Fleet,
    hosts: Sequence[Mapping[str, Any]],
    probes: Sequence[str],
    allow_unreachable: bool,
    prior: Mapping[str, str],
    now: Callable[[], str],
    hosts_digest: str = "",
) -> InventoryBundle:
    """Collect the selected probes one at a time, in sorted host order."""
    wanted = set(probes)
    bound = await _bind_probes(fleet, wanted)
    records: list[ProbeRecord] = []
    unreachable: list[str] = []
    for host in sorted(hosts, key=lambda h: h["name"]):
        name = host["name"]
        for record in await _host_probes(fleet, host, wanted, bound):
            if record is None:
                continue
            records.append(record)
            if record.payload.get("reachable") is False:
                unreachable.append(name)
    if unreachable and not allow_unreachable:
        raise InventoryRefused("HOST_UNREACHABLE", {"hosts": sorted(set(unreachable))})
    if "orchestrator" in wanted:
        records.extend(await _orchestrator_records(fleet, bound))
    return InventoryBundle(
        collected_at=now(),
        hosts_digest=hosts_digest,
        prior=dict(prior),
        probes=sorted_probes(records),
    )
