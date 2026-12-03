"""The inventory record set: plain dataclasses and the engine's canonical form (ARBORA-OPS-R959.2).

The engine owns canonical JSON and digests. Arbora hands it the record set as
text and keeps what it returns, so a byte never depends on this file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import medulla.engine as machine

SCHEMA = "inventory-records/v1"

__all__ = [
    "SCHEMA",
    "RecordEntity",
    "RecordRelationship",
    "RecordSet",
    "canonical_text",
    "digest_of",
]


def canonical_text(value: Any) -> str:
    """Sorted keys, no white space, UTF-8 text: the shape the engine digests."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(value: Any) -> str:
    """``sha256:`` and the engine digest of the canonical text of ``value``."""
    return str(machine.canonical_digest(canonical_text(value)))


@dataclass(frozen=True)
class RecordEntity:
    id: str
    node_type: str
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RecordRelationship:
    source: str
    relationship: str
    target: str


@dataclass(frozen=True)
class RecordSet:
    entities: tuple[RecordEntity, ...] = ()
    relationships: tuple[RecordRelationship, ...] = ()

    def to_object(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "entities": [
                {"id": e.id, "node_type": e.node_type, "properties": e.properties}
                for e in self.entities
            ],
            "relationships": [
                {"source": r.source, "relationship": r.relationship, "target": r.target}
                for r in self.relationships
            ],
        }

    @classmethod
    def from_object(cls, data: dict[str, Any]) -> RecordSet:
        return cls(
            entities=tuple(
                RecordEntity(e["id"], e["node_type"], dict(e["properties"]))
                for e in data["entities"]
            ),
            relationships=tuple(
                RecordRelationship(r["source"], r["relationship"], r["target"])
                for r in data["relationships"]
            ),
        )

    def checked(self) -> RecordSet:
        """The set after the engine's shape check, in canonical order.

        A shape refusal raises ``ValueError`` with ``<entity>: <constraint>``.
        """
        text = machine.machine_check_shapes(canonical_text(self.to_object()))
        return RecordSet.from_object(json.loads(text))

    def canonical_json(self) -> str:
        return str(machine.machine_canonical_json(canonical_text(self.to_object())))

    def digest(self) -> str:
        return str(machine.canonical_digest(self.canonical_json()))
