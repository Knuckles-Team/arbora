"""Structural doubles of the fourteen released medulla machine functions.

The pinned medulla (3.3.5) predates them; the doubles carry the shapes and
the documented semantics the released functions have, so the inventory logic
runs under test on this pin and against the real engine once the pin advances.
Remove them together with the pin-lag guards.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

#: The estate's two machines by host name, as ``machine_iri`` mints them.
IRIS = {
    "alpha": "urn:machine:uuid:" + "a" * 32,
    "beta": "urn:machine:uuid:" + "b" * 32,
}

#: The one lifecycle table ``machine_lifecycle_derive`` walks.
_EDGE_STATE = {
    "Ready": "active",
    "Drain": "draining",
    "Drained": "maintenance",
    "Retire": "retired",
}


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _canonical_json(text: str) -> str:
    """The engine's canonical records form: sorted keys, entities by id, edges by source."""
    data = json.loads(text)
    data["entities"] = sorted(data["entities"], key=lambda entity: entity["id"])
    data["relationships"] = sorted(
        data["relationships"],
        key=lambda rel: (rel["source"], rel["relationship"], rel["target"]),
    )
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def normalize_hosts_file(text: str) -> str:
    """The parsed hosts file: identity defaulted, hosts sorted by name."""
    import yaml

    doc = yaml.safe_load(text)
    if not isinstance(doc, dict) or doc.get("schema") != "hosts/v1":
        raise ValueError("unsupported schema")
    hosts: list[dict[str, Any]] = []
    for host in doc.get("hosts") or ():
        entry = dict(host)
        identity = dict(entry.get("identity") or {})
        entry["identity"] = {
            "system_uuid": identity.get("system_uuid"),
            "system_serial": identity.get("system_serial"),
            "management_mac": identity.get("management_mac"),
        }
        entry.setdefault("management_address", None)
        entry.setdefault("retired", False)
        hosts.append(entry)
    hosts.sort(key=lambda host: host["name"])
    return json.dumps({"hosts": hosts})


def machine_hosts_digest(text: str) -> str:
    return _sha(text)


def machine_normalize_key(kind: str, raw: str) -> str:
    return json.dumps({"kind": kind, "value": str(raw).strip().lower()})


def machine_iri(tenant: str, keys_json: str) -> str:
    for key in json.loads(keys_json):
        if key["kind"] == "host" and key["value"] in IRIS:
            return json.dumps({"iri": IRIS[key["value"]], "tier": "site"})
    raise ValueError("no machine for the identity keys")


def machine_key_ref(kind: str, value: str) -> str:
    return json.dumps(
        {"iri": f"urn:machinekey:{kind}:{value}", "key": f"{kind}:{value}"}
    )


def machine_host_entity(tenant: str, text: str, state: str) -> str:
    host = json.loads(text)
    return json.dumps(
        {"properties": {"machineName": host["name"], "machineLifecycleState": state}}
    )


def machine_component_ids(iri: str, kind: str, rows_json: str) -> str:
    return json.dumps(
        [f"{iri}:{kind}:{index}" for index in range(len(json.loads(rows_json)))]
    )


def machine_probe_id(iri: str, kind: str, digest: str) -> str:
    return f"{iri}:probe:{kind}:{digest}"


def machine_transition_id(iri: str, edge_id: str, evidence: str) -> str:
    return f"{iri}:transition:{edge_id}:{evidence}"


def machine_lifecycle_derive(prior: str, facts_json: str) -> str:
    facts = json.loads(facts_json)
    if prior == "commissioned" and facts["ready"] and not facts["health_failing"]:
        return json.dumps({"event": "Ready"})
    if prior == "active" and facts["drain_requested"]:
        return json.dumps({"event": "Drain"})
    if prior == "active" and facts["retire_requested"]:
        return json.dumps({"event": "Retire"})
    if prior == "draining" and facts["workloads_evacuated"]:
        return json.dumps({"event": "Drained"})
    return json.dumps({})


def machine_lifecycle_apply(prior: str, event: str, facts_json: str) -> str:
    return json.dumps({"state": _EDGE_STATE[event], "edge_id": f"{prior}-{event}"})


#: Every released machine function by its engine name.
MACHINE_DOUBLES = {
    "canonical_digest": _sha,
    "normalize_hosts_file": normalize_hosts_file,
    "machine_normalize_key": machine_normalize_key,
    "machine_iri": machine_iri,
    "machine_key_ref": machine_key_ref,
    "machine_host_entity": machine_host_entity,
    "machine_component_ids": machine_component_ids,
    "machine_probe_id": machine_probe_id,
    "machine_transition_id": machine_transition_id,
    "machine_hosts_digest": machine_hosts_digest,
    "machine_lifecycle_derive": machine_lifecycle_derive,
    "machine_lifecycle_apply": machine_lifecycle_apply,
    "machine_check_shapes": _canonical_json,
    "machine_canonical_json": _canonical_json,
}
