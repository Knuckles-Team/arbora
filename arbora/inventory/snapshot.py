"""The probe snapshot bundle (ARBORA-OPS-R959.3)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from arbora.inventory.records import digest_of
from arbora.inventory.refusal import InventoryRefused

SNAPSHOT_SCHEMA = "inventory-snapshot/v1"
_AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

__all__ = [
    "SNAPSHOT_SCHEMA",
    "InventoryBundle",
    "ProbeRecord",
    "sorted_probes",
    "verify_bundle",
]


class ProbeRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["system", "management", "orchestrator"]
    host: str | None
    connector: str
    tool: str
    payload: dict[str, Any]
    digest: str


def sorted_probes(probes: Any) -> tuple[ProbeRecord, ...]:
    """The probes in the one canonical order: ``(kind, host or "", tool)``."""
    return tuple(sorted(probes, key=lambda p: (p.kind, p.host or "", p.tool)))


class InventoryBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    schema_: str = Field(alias="schema", default=SNAPSHOT_SCHEMA)
    collected_at: str
    hosts_digest: str
    prior: dict[str, str] = Field(default_factory=dict)
    probes: tuple[ProbeRecord, ...] = ()

    @field_validator("collected_at")
    @classmethod
    def _at_shape(cls, value: str) -> str:
        if not _AT.match(value):
            raise ValueError("collected_at is RFC 3339 UTC with milliseconds")
        return value

    @field_validator("probes")
    @classmethod
    def _sorted(cls, value: tuple[ProbeRecord, ...]) -> tuple[ProbeRecord, ...]:
        return sorted_probes(value)

    def dump(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, mode="json")


def verify_bundle(
    bundle: InventoryBundle,
    hosts_digest: str,
    expected: Mapping[str, Any] | None = None,
) -> None:
    """Refuse ``SNAPSHOT_INVALID`` with one reason; ``expected`` names probes a replay needs."""
    from arbora.inventory.probes import payload_model

    def refuse(reason: str, **detail: Any) -> InventoryRefused:
        return InventoryRefused("SNAPSHOT_INVALID", {"reason": reason, **detail})

    if bundle.schema_ != SNAPSHOT_SCHEMA:
        raise refuse("schema")
    if bundle.hosts_digest != hosts_digest:
        raise refuse("hosts_changed")
    for probe in bundle.probes:
        if digest_of(probe.payload) != probe.digest:
            raise refuse("probe_digest", kind=probe.kind, host=probe.host)
    have = {(p.kind, p.host) for p in bundle.probes}
    for need in expected or ():
        if tuple(need) not in have:
            raise refuse("probe_missing", kind=need[0], host=need[1])
    for probe in bundle.probes:
        try:
            payload_model(probe.kind).model_validate(probe.payload)
        except ValueError as invalid:
            raise refuse("payload_shape", kind=probe.kind, host=probe.host) from invalid
