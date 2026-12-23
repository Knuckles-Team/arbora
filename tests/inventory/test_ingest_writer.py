"""Ingest through ``SourceIngest`` and the declaration (ARBORA-OPS-R959.7)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.ingest.source_readers import for_administrators
from arbora.fleet.declarations import Declarations
from arbora.inventory.declaration import CONNECTOR, DECLARATION, ENTITY_TYPES
from arbora.inventory.ingest import InventoryIngestWriter
from arbora.inventory.records import RecordEntity, RecordRelationship, RecordSet
from arbora.inventory.refusal import InventoryRefused

RECORDS = RecordSet(
    (
        RecordEntity("urn:machine:host:a", "Machine", {"machineName": "a"}),
        RecordEntity("urn:machine-part:p", "MemoryModule", {"componentSlot": "A1"}),
    ),
    (
        RecordRelationship(
            "urn:machine:host:a", "hasMemoryModule", "urn:machine-part:p"
        ),
    ),
)


def _writer(held: Any = None) -> InventoryIngestWriter:
    return InventoryIngestWriter(object(), held, governed=for_administrators)


@pytest.fixture
def submitted(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, Any]]:
    from scion_sdk.ingest import KnowledgeIngest

    calls: list[tuple[Any, Any]] = []

    async def submit(self: Any, binding: Any, changes: Any) -> Any:
        calls.append((binding, changes))
        return SimpleNamespace(affected_count=2, relationship_count=1)

    monkeypatch.setattr(KnowledgeIngest, "submit", submit)
    return calls


@pytest.mark.spec("ARBORA-OPS-R959.7")
@pytest.mark.asyncio
async def test_one_reconcile_changeset_carries_every_entity_and_relationship(
    submitted: list[tuple[Any, Any]],
) -> None:
    written = await _writer().write(RECORDS)
    assert written == {"affected": 2, "relationships": 1}
    [(binding, change)] = submitted
    # An administrator reads the inventory (ARBORA-OPS-R020.6.12).
    access = change.entities[0].properties["_governance"]
    assert access["access_read_roles"] == ["idm:administrator"]
    assert (binding.connector, binding.stream) == ("inventory-records", "machines")
    assert change.mode.value == "reconcile"
    assert set(change.live_ids) == {e.id for e in RECORDS.entities}
    assert [(e.id, e.node_type) for e in change.entities] == [
        (e.id, e.node_type) for e in RECORDS.entities
    ]
    assert [(r.source, r.relationship, r.target) for r in change.relationships] == [
        ("urn:machine:host:a", "hasMemoryModule", "urn:machine-part:p")
    ]


@pytest.mark.spec("ARBORA-OPS-R959.7")
@pytest.mark.asyncio
async def test_a_missing_mapping_refuses_mapping_undeclared(
    submitted: list[tuple[Any, Any]],
) -> None:
    held = Declarations()
    partial: dict[str, object] = {
        "schema_mappings": {t: {} for t in ENTITY_TYPES if t != "MemoryModule"}
    }
    held.remember(CONNECTOR, partial)
    with pytest.raises(InventoryRefused) as refused:
        await _writer(held).write(RECORDS)
    assert refused.value.code == "MAPPING_UNDECLARED"
    assert refused.value.details["record_types"] == ["MemoryModule"]
    assert submitted == []
    held.remember(CONNECTOR, DECLARATION.model_dump(mode="json"))
    await _writer(held).write(RECORDS)


@pytest.mark.spec("ARBORA-OPS-R959.7")
@pytest.mark.asyncio
async def test_an_empty_record_set_refuses(submitted: list[tuple[Any, Any]]) -> None:
    with pytest.raises(InventoryRefused) as refused:
        await _writer().write(RecordSet())
    assert refused.value.code == "INGEST_REFUSED"
    assert refused.value.details == {"reason": "empty_set"}
    assert submitted == []
