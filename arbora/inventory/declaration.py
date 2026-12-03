"""The ``connector://resources`` declaration of connector ``inventory-records`` (ARBORA-OPS-R959.7).

Built at import time from the machine data model; no manifest file is committed.
"""

from __future__ import annotations

import hashlib

from scion_sdk.manifest.model import SchemaMapping
from scion_sdk.manifest.sources import IngestSourceDeclaration

CONNECTOR = "inventory-records"
STREAM = "machines"
OBSERVATION_STREAM = "machine-observations"

ENTITY_TYPES: tuple[str, ...] = (
    "Machine",
    "MachineKey",
    "CentralProcessor",
    "MemoryModule",
    "StorageDevice",
    "NetworkInterface",
    "NetworkBond",
    "Accelerator",
    "ManagementController",
    "ProbeSnapshot",
    "MachineLifecycleTransitionRecord",
    "MachineObservation",
)

DECLARATION = IngestSourceDeclaration(
    connector=CONNECTOR,
    schema_mappings={t: SchemaMapping(ontology_class=t) for t in ENTITY_TYPES},
)

#: The digest the binding names: the sha256 of the declaration it is built from.
CONTRACT_DIGEST = hashlib.sha256(
    DECLARATION.model_dump_json(exclude_defaults=True).encode()
).hexdigest()
CONTRACT_IRI = f"contract:{CONNECTOR}"

__all__ = [
    "CONTRACT_DIGEST",
    "CONTRACT_IRI",
    "CONNECTOR",
    "DECLARATION",
    "ENTITY_TYPES",
    "OBSERVATION_STREAM",
    "STREAM",
]
