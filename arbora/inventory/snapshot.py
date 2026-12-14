"""The probe snapshot bundle (ARBORA-OPS-R959.3)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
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

    @field_validator("payload")
    @classmethod
    def _plain_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _plain_json(value)


def _plain_json(value: Any) -> Any:
    """JSON values as plain containers: the shape the engine digests.

    The pipeline admits params as deeply immutable JSON (mapping proxies),
    and pydantic keeps those proxies inside ``Any`` values; the digest and
    the builder read plain containers, so a replayed bundle is converted
    here, once, at validation.
    """
    if isinstance(value, Mapping):
        return {str(key): _plain_json(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_json(child) for child in value]
    return value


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


def _refuse(reason: str, **detail: Any) -> InventoryRefused:
    return InventoryRefused("SNAPSHOT_INVALID", {"reason": reason, **detail})


def _verify_bytes(bundle: InventoryBundle, hosts_digest: str) -> None:
    """The schema, the hosts digest, and every probe's own digest."""
    if bundle.schema_ != SNAPSHOT_SCHEMA:
        raise _refuse("schema")
    if bundle.hosts_digest != hosts_digest:
        raise _refuse("hosts_changed")
    for probe in bundle.probes:
        if digest_of(probe.payload) != probe.digest:
            raise _refuse("probe_digest", kind=probe.kind, host=probe.host)


def _verify_expected(
    bundle: InventoryBundle, expected: Sequence[tuple[str, str | None]] | None
) -> None:
    """Every probe a replay names is in the bundle."""
    have = {(p.kind, p.host) for p in bundle.probes}
    for need in expected or ():
        if tuple(need) not in have:
            raise _refuse("probe_missing", kind=need[0], host=need[1])


def _verify_shapes(bundle: InventoryBundle) -> None:
    """Every payload still validates against its kind's model."""
    from arbora.inventory.probes import payload_model

    for probe in bundle.probes:
        try:
            payload_model(probe.kind).model_validate(probe.payload)
        except ValueError as invalid:
            raise _refuse(
                "payload_shape", kind=probe.kind, host=probe.host
            ) from invalid


def verify_bundle(
    bundle: InventoryBundle,
    hosts_digest: str,
    expected: Sequence[tuple[str, str | None]] | None = None,
) -> None:
    """Refuse ``SNAPSHOT_INVALID`` with one reason; ``expected`` names probes a replay needs."""
    _verify_bytes(bundle, hosts_digest)
    _verify_expected(bundle, expected)
    _verify_shapes(bundle)
