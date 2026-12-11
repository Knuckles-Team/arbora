"""The pure record builder (ARBORA-OPS-R959.2).

These run against structural doubles of the released engine functions until
the pin advances; the bytes they assert are the doubles' canonical form.
"""

from __future__ import annotations

import json
import re
from typing import Any

import medulla.engine as machine
import pytest

from arbora.inventory.build import build_records
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle
from tests.inventory._world import (
    COLLECTED_AT,
    HOSTS_DIGEST,
    HOSTS_YAML,
    TENANT,
    UUID_A,
    bundle,
)


def _entity(records: dict[str, Any], node_type: str, **wanted: Any) -> dict[str, Any]:
    """The first entity of a node type whose properties carry the wanted values."""
    return next(
        e
        for e in records["entities"]
        if e["node_type"] == node_type
        and all(e["properties"].get(key) == value for key, value in wanted.items())
    )


def _records(yaml: str = HOSTS_YAML, snapshot: InventoryBundle | None = None) -> str:
    return build_records(
        TENANT, yaml, snapshot or bundle(HOSTS_DIGEST)
    ).canonical_json()


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_same_hosts_and_snapshot_give_byte_identical_records() -> None:
    first, second = _records(), _records()
    assert first == second
    assert json.loads(first)["schema"] == "inventory-records/v1"


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_host_order_and_probe_order_do_not_change_bytes() -> None:
    head, _, rest = HOSTS_YAML.partition("  - name: beta")
    beta, _, alpha = rest.partition("  - name: alpha")
    swapped = head + "  - name: alpha" + alpha + "  - name: beta" + beta
    original = bundle(HOSTS_DIGEST)
    shuffled = original.model_copy(update={"probes": tuple(reversed(original.probes))})
    assert _records(swapped, shuffled) == _records()


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_timestamps_appear_only_in_observed_at() -> None:
    records = json.loads(_records())
    holders = {
        key
        for entity in records["entities"]
        for key, value in entity["properties"].items()
        if value == COLLECTED_AT
    }
    assert holders == {"observedAt"}
    assert not re.search(
        r"\d{4}-\d{2}-\d{2}T",
        json.dumps([e for e in records["entities"] if e["node_type"] == "Machine"]),
    )


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_identity_conflict_refuses() -> None:
    other = HOSTS_YAML.replace(UUID_A, "323e4567-e89b-12d3-a456-426614174000", 1)
    with pytest.raises(InventoryRefused) as refused:
        build_records(TENANT, other, bundle(str(machine.machine_hosts_digest(other))))
    assert refused.value.code == "IDENTITY_CONFLICT"
    assert refused.value.details == {"host": "alpha", "kind": "uuid"}


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_duplicate_machine_refuses() -> None:
    twin = HOSTS_YAML.replace("223e4567-e89b-12d3-a456-426614174000", UUID_A)
    snapshot = bundle(str(machine.machine_hosts_digest(twin)))
    with pytest.raises(InventoryRefused) as refused:
        build_records(TENANT, twin, snapshot)
    assert refused.value.code in {"IDENTITY_DUPLICATE", "IDENTITY_CONFLICT"}
    if refused.value.code == "IDENTITY_DUPLICATE":
        assert refused.value.details == {"hosts": ["alpha", "beta"]}


def _component_id(machine_iri: str, kind: str, properties: dict[str, Any]) -> str:
    """The id the engine's component function names for one part row."""
    [expected] = json.loads(
        machine.machine_component_ids(
            machine_iri,
            kind,
            json.dumps([properties], sort_keys=True, separators=(",", ":")),
        )
    )
    return expected


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_component_ids_use_the_natural_key_order() -> None:
    records = json.loads(_records())
    machine_iri = _entity(records, "Machine", machineName="alpha")["id"]
    nic = _entity(records, "NetworkInterface", interfaceName="eth0")
    assert nic["id"] == _component_id(machine_iri, "nic", nic["properties"])
    bond = next(
        e
        for e in records["entities"]
        if e["node_type"] == "NetworkBond" and e["id"].startswith(machine_iri + ":")
    )
    assert bond["id"] == _component_id(machine_iri, "bond", bond["properties"])


@pytest.mark.spec("ARBORA-OPS-R959.2")
def test_bond_member_edges_stay_inside_one_machine() -> None:
    records = json.loads(_records())
    bonds = {
        (r["source"], r["target"])
        for r in records["relationships"]
        if r["relationship"] == "bondMember"
    }
    # The estate carries the one probe payload on both machines: every bond
    # part sources exactly its machine's two member edges, and each edge
    # stays inside one machine.
    bond_ids = sorted(
        e["id"] for e in records["entities"] if e["node_type"] == "NetworkBond"
    )
    assert sorted({source for source, _ in bonds}) == bond_ids
    assert len(bonds) == 4
    for source, target in bonds:
        assert sum(1 for s, _ in bonds if s == source) == 2
        assert source.rsplit(":bond:", 1)[0] == target.rsplit(":nic:", 1)[0]
