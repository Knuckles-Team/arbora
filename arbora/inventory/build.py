"""The pure record builder: hosts file and probe bundle to records, no I/O (ARBORA-OPS-R959.2)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

import medulla.engine as machine

from arbora.inventory.facts import (
    LifecycleStep,
    lifecycle_facts,
    lifecycle_step,
    matched_nodes,
)
from arbora.inventory.records import (
    RecordEntity,
    RecordRelationship,
    RecordSet,
    canonical_text,
)
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle, ProbeRecord
from arbora.pin_lag.medulla import require_machine_functions

__all__ = ["BuiltMachine", "build_machines", "build_records"]

_OWNER: Mapping[str, str] = MappingProxyType(
    {
        "processor": "hasProcessor",
        "memory": "hasMemoryModule",
        "storage": "hasStorageDevice",
        "nic": "hasNetworkInterface",
        "bond": "hasNetworkBond",
        "accelerator": "hasAccelerator",
        "management": "hasManagementController",
    }
)
_CLASS: Mapping[str, str] = MappingProxyType(
    {
        "processor": "CentralProcessor",
        "memory": "MemoryModule",
        "storage": "StorageDevice",
        "nic": "NetworkInterface",
        "bond": "NetworkBond",
        "accelerator": "Accelerator",
        "management": "ManagementController",
    }
)


class BuiltMachine:
    def __init__(
        self, name: str, iri: str, tier: str, state: str, edge_id: str | None
    ) -> None:
        self.name, self.iri, self.tier, self.state, self.edge_id = (
            name,
            iri,
            tier,
            state,
            edge_id,
        )

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "iri": self.iri,
            "tier": self.tier,
            "state": self.state,
            "edge_id": self.edge_id,
        }


def _refused_hosts(text: str) -> InventoryRefused:
    try:
        record = json.loads(text)
    except ValueError:
        return InventoryRefused("HOSTS_FILE_INVALID", {"reason": "malformed"})
    return InventoryRefused(
        "HOSTS_FILE_INVALID",
        {"reason": record.get("reason"), "pointer": record.get("pointer")},
    )


def normalized_hosts(hosts_yaml: str) -> list[dict[str, Any]]:
    try:
        return list(json.loads(machine.normalize_hosts_file(hosts_yaml))["hosts"])
    except ValueError as refused:
        raise _refused_hosts(str(refused)) from refused


def _normal(kind: str, raw: str, host: str) -> dict[str, str] | None:
    """One normalized key; a placeholder drops, any other refusal refuses the host."""
    try:
        return dict(json.loads(machine.machine_normalize_key(kind, raw)))
    except ValueError as refused:
        text = str(refused)
        if text.endswith(":placeholder"):
            return None
        raise InventoryRefused(
            "HOSTS_FILE_INVALID", {"reason": text.split(":", 1)[-1], "host": host}
        ) from refused


def _probe_of(bundle: InventoryBundle, kind: str, host: str) -> ProbeRecord | None:
    for probe in bundle.probes:
        if probe.kind == kind and probe.host == host:
            return probe
    return None


def _candidates(
    host: Mapping[str, Any], bundle: InventoryBundle
) -> list[tuple[str, str]]:
    """Every identity signal for one host: its pins, its probes, its orchestrator node."""
    name = host["name"]
    candidates: list[tuple[str, str]] = [("host", name)]
    pins = host["identity"]
    for kind, key in (
        ("uuid", "system_uuid"),
        ("serial", "system_serial"),
        ("bmc", "management_mac"),
    ):
        if pins.get(key):
            candidates.append((kind, pins[key]))
    info = _payload(bundle, "system", name).get("system") or {}
    for kind in ("uuid", "serial"):
        if info.get(kind):
            candidates.append((kind, info[kind]))
    controller = (_payload(bundle, "management", name).get("controller") or {}).get(
        "id"
    )
    if controller:
        candidates.append(("bmc", controller))
    for node in matched_nodes(host, [], bundle):
        if node.get("system_uuid"):
            candidates.append(("uuid", node["system_uuid"]))
    return candidates


def _identity_keys(
    host: Mapping[str, Any], bundle: InventoryBundle
) -> list[dict[str, str]]:
    name = host["name"]
    values: dict[str, str] = {}
    for kind, raw in _candidates(host, bundle):
        normal = _normal(kind, raw, name)
        if normal is None:
            continue
        seen = values.get(kind)
        if seen is not None and seen != normal["value"]:
            raise InventoryRefused("IDENTITY_CONFLICT", {"host": name, "kind": kind})
        values[kind] = normal["value"]
    return [{"kind": k, "value": v} for k, v in sorted(values.items())]


def _text(properties: dict[str, Any], name: str, value: Any) -> None:
    if value is not None and value != "":
        properties[name] = value


def _parts(system: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    parts: dict[str, list[dict[str, Any]]] = {kind: [] for kind in _OWNER}
    for item in system.get("processors", ()):
        p: dict[str, Any] = {
            "socketIndex": item["socket"],
            "coreCount": item["cores"],
            "threadCount": item["threads"],
        }
        _text(p, "model", item.get("model"))
        parts["processor"].append(p)
    for item in system.get("memory_modules", ()):
        p = {"componentSlot": item["slot"], "capacityBytes": item["size_bytes"]}
        _text(p, "serialNumber", item.get("serial"))
        _text(p, "model", item.get("model"))
        parts["memory"].append(p)
    for item in system.get("storage_devices", ()):
        p = {
            "deviceName": item["name"],
            "capacityBytes": item["size_bytes"],
            "storageMedium": item["medium"],
        }
        _text(p, "model", item.get("model"))
        _text(p, "serialNumber", item.get("serial"))
        parts["storage"].append(p)
    for item in system.get("network_interfaces", ()):
        p = {"interfaceName": item["name"], "linkState": item["link"]}
        _text(p, "macAddress", item.get("mac"))
        _text(p, "speedMegabits", item.get("speed_megabits"))
        parts["nic"].append(p)
    for item in system.get("network_bonds", ()):
        parts["bond"].append({"bondName": item["name"], "bondMode": item["mode"]})
    for item in system.get("accelerators", ()):
        p = {"acceleratorKind": item["kind"]}
        _text(p, "model", item.get("model"))
        _text(p, "capacityBytes", item.get("memory_bytes"))
        _text(p, "serialNumber", item.get("serial"))
        _text(p, "pciAddress", item.get("pci_address"))
        parts["accelerator"].append(p)
    return parts


def _machine_extras(
    host: Mapping[str, Any], system: Mapping[str, Any]
) -> dict[str, Any]:
    extra: dict[str, Any] = {
        "machineAddress": list(host["addresses"]),
        "retireRequested": bool(host["retired"]),
    }
    if host["roles"]:
        extra["machineRole"] = list(host["roles"])
    if host["groups"]:
        extra["machineGroup"] = list(host["groups"])
    _text(extra, "managementAddress", host.get("management_address"))
    _text(extra, "sshCredentialRef", host["credentials"].get("ssh"))
    _text(extra, "managementCredentialRef", host["credentials"].get("management"))
    info, os_info = system.get("system") or {}, system.get("os") or {}
    _text(extra, "manufacturer", info.get("manufacturer"))
    _text(extra, "model", info.get("model"))
    _text(extra, "operatingSystem", os_info.get("name"))
    _text(extra, "kernelVersion", os_info.get("kernel"))
    _text(extra, "architecture", os_info.get("architecture"))
    if system.get("processors"):
        extra["processorCount"] = len(system["processors"])
        extra["coreCount"] = sum(p["cores"] for p in system["processors"])
        extra["threadCount"] = sum(p["threads"] for p in system["processors"])
    if system.get("memory_total_bytes"):
        extra["memoryTotalBytes"] = system["memory_total_bytes"]
    return extra


def _anchors(
    host: Mapping[str, Any], keys: Sequence[Mapping[str, str]]
) -> list[tuple[str, str]]:
    """The known keys of a machine as ``(kind, raw)``: its identity keys and its host names."""
    known = [(k["kind"], k["value"]) for k in keys]
    for address in (*host["addresses"], host.get("management_address")):
        if address:
            known.append(("host", address))
    return known


def _machine_pins(keys: Sequence[Mapping[str, str]]) -> dict[str, str | None]:
    """The three identity pins the engine entity takes, by key kind."""
    return {
        "system_uuid": next((k["value"] for k in keys if k["kind"] == "uuid"), None),
        "system_serial": next(
            (k["value"] for k in keys if k["kind"] == "serial"), None
        ),
        "management_mac": next((k["value"] for k in keys if k["kind"] == "bmc"), None),
    }


def _key_refs(
    name: str, host: Mapping[str, Any], keys: Sequence[Mapping[str, str]]
) -> list[dict[str, str]]:
    """One MachineKey reference per known identity anchor of the machine."""
    refs: list[dict[str, str]] = []
    for kind, raw in _anchors(host, keys):
        key = _normal(kind, raw, name)
        if key is not None:
            refs.append(json.loads(machine.machine_key_ref(key["kind"], key["value"])))
    return refs


def _machine_body(
    tenant: str,
    host: Mapping[str, Any],
    keys: Sequence[Mapping[str, str]],
    bundle: InventoryBundle,
    state: str,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """The machine entity's properties and its identity key references."""
    pins = _machine_pins(keys)
    entity = json.loads(
        machine.machine_host_entity(
            tenant, canonical_text({**host, "identity": pins}), state
        )
    )
    system = _payload(bundle, "system", host["name"])
    properties = {**entity["properties"], **_machine_extras(host, system)}
    refs = _key_refs(host["name"], host, keys)
    known = sorted({r["key"] for r in refs} | set(properties.get("machineKey", [])))
    properties["machineKey"] = known
    return refs, properties


def _add_parts(
    iri: str,
    system: Mapping[str, Any],
    entities: list[RecordEntity],
    relationships: list[RecordRelationship],
) -> tuple[dict[str, str], dict[str, str]]:
    """Every part entity and its ownership edge; returns interface ids by name and bond ids by name."""
    interface_ids: dict[str, str] = {}
    bond_ids: dict[str, str] = {}
    for kind, rows in _parts(system).items():
        ids = json.loads(machine.machine_component_ids(iri, kind, canonical_text(rows)))
        for row, part_id in zip(rows, ids, strict=True):
            if part_id is None:
                continue
            entities.append(RecordEntity(part_id, _CLASS[kind], row))
            relationships.append(RecordRelationship(iri, _OWNER[kind], part_id))
            if kind == "nic":
                interface_ids[row["interfaceName"]] = part_id
            elif kind == "bond":
                bond_ids[row["bondName"]] = part_id
    return interface_ids, bond_ids


def _bond_edges(
    system: Mapping[str, Any],
    interface_ids: Mapping[str, str],
    bond_ids: Mapping[str, str],
) -> list[RecordRelationship]:
    """Bond membership edges from each bond part to its member interface parts."""
    edges: list[RecordRelationship] = []
    for bond in system.get("network_bonds", ()):
        bond_id = bond_ids.get(bond["name"])
        if bond_id is None:
            continue
        for member in bond["members"]:
            if member in interface_ids:
                edges.append(
                    RecordRelationship(bond_id, "bondMember", interface_ids[member])
                )
    return edges


def _controller_records(
    iri: str, bundle: InventoryBundle, name: str
) -> tuple[list[RecordEntity], list[RecordRelationship]]:
    """The management controller part, when its probe named one."""
    management = _probe_of(bundle, "management", name)
    controller = (
        (management.payload.get("controller") or {}) if management is not None else {}
    )
    if not controller.get("id"):
        return [], []
    row: dict[str, Any] = {"controllerId": controller["id"]}
    _text(row, "managementAddress", controller.get("address"))
    _text(row, "firmwareVersion", controller.get("firmware_version"))
    _text(row, "model", controller.get("model"))
    [part_id] = json.loads(
        machine.machine_component_ids(iri, "management", canonical_text([row]))
    )
    entities = [RecordEntity(part_id, "ManagementController", row)]
    relationships = [RecordRelationship(iri, "hasManagementController", part_id)]
    return entities, relationships


def _observed_probes(
    host: Mapping[str, Any],
    keys: Sequence[Mapping[str, str]],
    bundle: InventoryBundle,
    name: str,
) -> list[ProbeRecord]:
    """The host's own probes plus the orchestrator probes that name it."""
    own = [p for p in bundle.probes if p.host == name]
    named = [
        p
        for p in bundle.probes
        if p.kind == "orchestrator" and matched_nodes(host, keys, _only(bundle, p))
    ]
    return own + named


def _probe_records(
    iri: str, bundle: InventoryBundle, observed: Sequence[ProbeRecord]
) -> tuple[list[RecordEntity], list[RecordRelationship]]:
    """One ProbeSnapshot entity per observed probe, each observing the machine."""
    entities: list[RecordEntity] = []
    relationships: list[RecordRelationship] = []
    for probe in observed:
        probe_id = machine.machine_probe_id(iri, probe.kind, probe.digest)
        entities.append(
            RecordEntity(
                probe_id,
                "ProbeSnapshot",
                {
                    "probeKind": probe.kind,
                    "connector": probe.connector,
                    "tool": probe.tool,
                    "probeDigest": probe.digest,
                    "observedAt": bundle.collected_at,
                },
            )
        )
        relationships.append(RecordRelationship(probe_id, "observes", iri))
    return entities, relationships


def _transition_records(
    iri: str, bundle: InventoryBundle, step: LifecycleStep
) -> tuple[list[RecordEntity], list[RecordRelationship]]:
    """The lifecycle transition record, when the step fired an edge."""
    if step.event is None or not step.edge_id or not step.evidence_digest:
        return [], []
    transition = machine.machine_transition_id(iri, step.edge_id, step.evidence_digest)
    entities = [
        RecordEntity(
            transition,
            "MachineLifecycleTransitionRecord",
            {
                "previousState": step.previous,
                "nextState": step.state,
                "appliedEdgeId": step.edge_id,
                "firedByEvent": step.event,
                "evidenceDigest": step.evidence_digest,
                "observedAt": bundle.collected_at,
            },
        )
    ]
    relationships = [RecordRelationship(transition, "transitionOf", iri)]
    return entities, relationships


def build_machines(
    tenant: str, hosts_yaml: str, bundle: InventoryBundle
) -> tuple[RecordSet, list[BuiltMachine]]:
    require_machine_functions()
    hosts = normalized_hosts(hosts_yaml)
    entities: list[RecordEntity] = []
    relationships: list[RecordRelationship] = []
    built: list[BuiltMachine] = []
    owners: dict[str, str] = {}
    for host in hosts:
        name = host["name"]
        keys = _identity_keys(host, bundle)
        chosen = json.loads(machine.machine_iri(tenant, canonical_text(keys)))
        iri = chosen["iri"]
        if iri in owners:
            raise InventoryRefused(
                "IDENTITY_DUPLICATE", {"hosts": sorted([owners[iri], name])}
            )
        owners[iri] = name
        facts = lifecycle_facts(host, keys, bundle)
        own = [p.digest for p in bundle.probes if p.host == name]
        step = lifecycle_step(bundle.prior.get(name), facts, own)
        refs, properties = _machine_body(tenant, host, keys, bundle, step.state)
        # The canonical machine carries its identity tier (the MEDULLA-MACHINE
        # data model): the served description selects machines by this row.
        properties["identityTier"] = chosen["tier"]
        entities.append(RecordEntity(iri, "Machine", properties))
        for ref in refs:
            entities.append(
                RecordEntity(ref["iri"], "MachineKey", {"machineKey": ref["key"]})
            )
            relationships.append(RecordRelationship(ref["iri"], "identifies", iri))
        system = _payload(bundle, "system", name)
        interface_ids, bond_ids = _add_parts(iri, system, entities, relationships)
        relationships.extend(_bond_edges(system, interface_ids, bond_ids))
        controller_entities, controller_edges = _controller_records(iri, bundle, name)
        entities.extend(controller_entities)
        relationships.extend(controller_edges)
        probe_entities, probe_edges = _probe_records(
            iri, bundle, _observed_probes(host, keys, bundle, name)
        )
        entities.extend(probe_entities)
        relationships.extend(probe_edges)
        step_entities, step_edges = _transition_records(iri, bundle, step)
        entities.extend(step_entities)
        relationships.extend(step_edges)
        built.append(BuiltMachine(name, iri, chosen["tier"], step.state, step.edge_id))
    records = RecordSet(tuple(entities), tuple(relationships)).checked()
    return records, sorted(built, key=lambda m: m.name)


def _payload(bundle: InventoryBundle, kind: str, host: str) -> dict[str, Any]:
    probe = _probe_of(bundle, kind, host)
    return probe.payload if probe is not None else {}


def _only(bundle: InventoryBundle, probe: ProbeRecord) -> InventoryBundle:
    return bundle.model_copy(update={"probes": (probe,)})


def build_records(tenant: str, hosts_yaml: str, bundle: InventoryBundle) -> RecordSet:
    """The canonical record set of one build; the same inputs give the same bytes."""
    return build_machines(tenant, hosts_yaml, bundle)[0]
