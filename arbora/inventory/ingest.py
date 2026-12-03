"""Ingest through ``SourceIngest`` and the ``inventory-records`` declaration (ARBORA-OPS-R959.7)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from arbora.inventory.declaration import (
    CONNECTOR,
    CONTRACT_DIGEST,
    CONTRACT_IRI,
    ENTITY_TYPES,
    OBSERVATION_STREAM,
    STREAM,
)
from arbora.inventory.records import RecordSet
from arbora.inventory.refusal import InventoryRefused

__all__ = ["InventoryIngestWriter"]


@dataclass
class InventoryIngestWriter:
    """One reconcile ``ChangeSet`` over the binding ``inventory-records``/``machines``."""

    client: Any
    #: The fleet's captured declarations (the ``fleet_declarations`` binding).
    declarations: Any = None

    def _require_declared(self) -> None:
        held = self.declarations
        if held is None or held.declaration_of(CONNECTOR) is None:
            return
        missing = [
            t for t in ENTITY_TYPES if held.declared_mapping(CONNECTOR, t) is None
        ]
        if missing:
            raise InventoryRefused(
                "MAPPING_UNDECLARED", {"connector": CONNECTOR, "record_types": missing}
            )

    async def write(self, records: RecordSet) -> dict[str, int]:
        """Reconcile the machine records; an empty set refuses."""
        if not records.entities:
            raise InventoryRefused("INGEST_REFUSED", {"reason": "empty_set"})
        return await self._submit(records, STREAM, reconcile=True)

    async def write_observations(self, records: RecordSet) -> dict[str, int]:
        """Append the pressure observations; none is a no-op."""
        if not records.entities:
            return {"affected": 0, "relationships": 0}
        return await self._submit(records, OBSERVATION_STREAM, reconcile=False)

    async def _submit(
        self, records: RecordSet, stream: str, *, reconcile: bool
    ) -> dict[str, int]:
        from scion_sdk.ingest import (
            ChangeSet,
            Entity,
            IngestBinding,
            KnowledgeIngest,
            Relationship,
        )
        from scion_sdk.ingest.errors import IngestError
        from scion_sdk.ingest.model import SourceIngestionMode
        from scion_sdk.ingest.transport import MedullaIngestTransport

        self._require_declared()
        mode = SourceIngestionMode.RECONCILE
        if not reconcile:
            append = getattr(SourceIngestionMode, "APPEND", None)
            if append is None:
                raise InventoryRefused(
                    "UNAVAILABLE", {"reason": "the ingest SDK has no append mode"}
                )
            mode = append
        change = ChangeSet(
            entities=tuple(
                Entity(id=e.id, node_type=e.node_type, properties=e.properties)
                for e in records.entities
            ),
            relationships=tuple(
                Relationship(
                    source=r.source, target=r.target, relationship=r.relationship
                )
                for r in records.relationships
            ),
            mode=mode,
            live_ids=tuple(e.id for e in records.entities) if reconcile else None,
        )
        binding = IngestBinding(
            connector=CONNECTOR,
            stream=stream,
            contract_iri=CONTRACT_IRI,
            contract_digest=CONTRACT_DIGEST,
        )
        ingest = KnowledgeIngest(MedullaIngestTransport(self.client))
        try:
            receipt = await ingest.submit(binding, change)
        except IngestError as refused:
            raise InventoryRefused(
                "INGEST_REFUSED", {"engine_code": getattr(refused, "code", "")}
            ) from refused
        return {
            "affected": int(receipt.affected_count),
            "relationships": int(receipt.relationship_count),
        }
