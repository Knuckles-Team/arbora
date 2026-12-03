"""The probe snapshot bundle (ARBORA-OPS-R959.3)."""

from __future__ import annotations

import json

import medulla.engine as machine
import pytest

from arbora.inventory.records import canonical_text
from arbora.inventory.refusal import InventoryRefused
from arbora.inventory.snapshot import InventoryBundle, verify_bundle
from tests.inventory._world import HOSTS_YAML, bundle

DIGEST = str(machine.machine_hosts_digest(HOSTS_YAML))


@pytest.mark.spec("ARBORA-OPS-R959.3")
def test_bundle_round_trips_with_stable_bytes() -> None:
    first = bundle(DIGEST)
    text = canonical_text(first.dump())
    again = InventoryBundle.model_validate_json(text)
    assert canonical_text(again.dump()) == text
    kinds = [(p.kind, p.host or "", p.tool) for p in again.probes]
    assert kinds == sorted(kinds)
    verify_bundle(again, DIGEST)
    assert json.loads(text)["schema"] == "inventory-snapshot/v1"


@pytest.mark.spec("ARBORA-OPS-R959.3")
def test_each_invalid_reason_refuses_snapshot_invalid() -> None:
    good = bundle(DIGEST)

    def reason(
        candidate: InventoryBundle, expected: tuple[tuple[str, str | None], ...] = ()
    ) -> str:
        with pytest.raises(InventoryRefused) as refused:
            verify_bundle(candidate, DIGEST, expected)
        assert refused.value.code == "SNAPSHOT_INVALID"
        return str(refused.value.details["reason"])

    assert (
        reason(good.model_copy(update={"schema_": "inventory-snapshot/v0"})) == "schema"
    )
    assert (
        reason(good.model_copy(update={"hosts_digest": "sha256:" + "0" * 64}))
        == "hosts_changed"
    )
    tampered = good.probes[0].model_copy(update={"digest": "sha256:" + "0" * 64})
    assert (
        reason(good.model_copy(update={"probes": (tampered, *good.probes[1:])}))
        == "probe_digest"
    )
    assert reason(good, (("system", "gamma"),)) == "probe_missing"
    from arbora.inventory.records import digest_of

    bad_payload = {"schema": "inventory-probe-system/v1", "reachable": True, "bogus": 1}
    bad = good.probes[0].model_copy(
        update={"payload": bad_payload, "digest": digest_of(bad_payload)}
    )
    assert (
        reason(good.model_copy(update={"probes": (bad, *good.probes[1:])}))
        == "payload_shape"
    )
