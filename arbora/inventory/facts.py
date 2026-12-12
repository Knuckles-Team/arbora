"""Lifecycle evidence and the one lifecycle step (ARBORA-OPS-R959.5)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import medulla.engine as machine

from arbora.inventory.records import canonical_text, digest_of
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle, ProbeRecord

__all__ = ["LifecycleStep", "lifecycle_facts", "lifecycle_step", "matched_nodes"]

INITIAL_STATE = "commissioned"


@dataclass(frozen=True)
class LifecycleStep:
    state: str
    previous: str
    event: str | None = None
    edge_id: str | None = None
    evidence_digest: str | None = None


def _probe(bundle: InventoryBundle, kind: str, host: str) -> ProbeRecord | None:
    for probe in bundle.probes:
        if probe.kind == kind and probe.host == host:
            return probe
    return None


def _key_value(machine_keys: Sequence[Any], kind: str) -> str | None:
    for key in machine_keys:
        text = f"{key['kind']}:{key['value']}" if isinstance(key, Mapping) else str(key)
        if text.startswith(f"{kind}:"):
            return text.split(":", 1)[1]
    return None


def _node_matches(
    node: Mapping[str, Any], uuid: str | None, addresses: set[str], name: str
) -> bool:
    """A node belongs to the host by system UUID, by name, or by a shared address."""
    node_uuid = (node.get("system_uuid") or "").lower()
    if uuid and node_uuid == uuid:
        return True
    if node.get("name") == name:
        return True
    return bool(addresses & {a.lower() for a in node.get("addresses", ())})


def matched_nodes(
    host: Mapping[str, Any], machine_keys: Sequence[Any], bundle: InventoryBundle
) -> list[dict[str, Any]]:
    """Orchestrator nodes of the host: by system UUID, then name, then a shared address."""
    uuid = _key_value(machine_keys, "uuid")
    addresses = {a.lower() for a in host.get("addresses", ())}
    name = host["name"]
    return [
        node
        for probe in bundle.probes
        if probe.kind == "orchestrator"
        for node in probe.payload.get("nodes", ())
        if _node_matches(node, uuid, addresses, name)
    ]


def _reachable(system: ProbeRecord | None, management: ProbeRecord | None) -> bool:
    """The system probe answers for the host; else the management probe, powered on."""
    if system is not None:
        return bool(system.payload.get("reachable"))
    if management is not None:
        powered = management.payload.get("power") == "on"
        return bool(management.payload.get("reachable")) and powered
    return False


def _unreachable(system: ProbeRecord | None, management: ProbeRecord | None) -> bool:
    """Either probe came back explicitly unreachable."""
    return any(
        p.payload.get("reachable") is False
        for p in (system, management)
        if p is not None
    )


def _failing(node: Mapping[str, Any]) -> bool:
    """A node that is not ready, or reports disk or memory pressure."""
    return (
        not node.get("ready")
        or bool(node.get("disk_pressure"))
        or bool(node.get("memory_pressure"))
    )


def _drain_requested(nodes: Sequence[Any]) -> bool:
    return any(n.get("availability") in {"drain", "cordoned"} for n in nodes)


def _workloads_evacuated(nodes: Sequence[Any]) -> bool:
    return all(n.get("workload_count") == 0 for n in nodes)


def lifecycle_facts(
    host: Mapping[str, Any], machine_keys: Sequence[Any], bundle: InventoryBundle
) -> dict[str, bool]:
    system = _probe(bundle, "system", host["name"])
    management = _probe(bundle, "management", host["name"])
    nodes = matched_nodes(host, machine_keys, bundle)
    reachable = _reachable(system, management)
    thermal = bool(management and management.payload.get("thermal_critical"))
    pressure = any(_failing(n) for n in nodes)
    return {
        "reachable": reachable,
        "ready": reachable and all(n.get("ready") for n in nodes),
        "health_failing": _unreachable(system, management) or thermal or pressure,
        "drain_requested": _drain_requested(nodes),
        "workloads_evacuated": _workloads_evacuated(nodes),
        "retire_requested": bool(host.get("retired")),
    }


def lifecycle_step(
    prior_state: str | None,
    facts: Mapping[str, bool],
    probe_digests: Sequence[str] = (),
) -> LifecycleStep:
    """At most one transition: derive the event, apply it, return the evidence digest."""
    prior = prior_state or INITIAL_STATE
    facts_json = canonical_text(dict(facts))
    derived = json.loads(machine.machine_lifecycle_derive(prior, facts_json))
    event = derived.get("event")
    if event is None:
        return LifecycleStep(state=prior, previous=prior)
    try:
        applied = json.loads(machine.machine_lifecycle_apply(prior, event, facts_json))
    except ValueError as refused:
        raise InventoryRefused(
            "TRANSITION_REFUSED", {"detail": str(refused)}
        ) from refused
    evidence = digest_of(
        {
            "event": event,
            "facts": dict(facts),
            "prior": prior,
            "probes": sorted(probe_digests),
        }
    )
    return LifecycleStep(
        state=applied["state"],
        previous=prior,
        event=event,
        edge_id=applied["edge_id"],
        evidence_digest=evidence,
    )
