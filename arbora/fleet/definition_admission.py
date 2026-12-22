"""Pack definitions admitted before the import step (ARBORA-FLEET-R002.5, R002.7).

``FleetOnboarding.onboard`` and the catalog refresh call :meth:`DefinitionAdmission.admit`
before the pack import. Each tool, prompt or skill of the captured pack becomes a
:class:`~arbora.api.domain.fleet.definitions.VersionedDefinition`; a higher version over an
admitted one asks the engine ``Decide`` ``SkillUpgrade`` question through the
engine port and applies the answer (``admit_definition``). Any refusal leaves
the prior generation active and no import runs. A success writes one
``DefinitionAdmissionReceipt`` per changed definition into the caller's tenant;
the receipt holds digests and ids, never a body.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import yaml

from arbora.api.domain.fleet.admission_models import AdmissionRefused
from arbora.api.domain.fleet.definitions import (
    DefinitionAdmissionReceipt,
    DefinitionGeneration,
    DefinitionRefused,
    VersionedDefinition,
    canonical_digest,
    needs_decision,
    parse_definition,
)
from arbora.api.domain.fleet.engine_admission import SkillUpgradeQuestion
from arbora.fleet.catalog_graph import (
    KG,
    RDF_TYPE,
    _body,
    _json,
    _kind,
)

__all__ = ["DefinitionAdmission", "definitions_from_pack", "receipt_triples"]

_KINDS = frozenset({"tool", "prompt", "skill"})


def _contract_fields(schema: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    required = set(schema.get("required") or ())
    props = schema.get("properties") or {}
    return tuple(
        {
            "name": str(name),
            "required": name in required,
            "type_name": str((spec or {}).get("type", "any")),
        }
        for name, spec in sorted(props.items())
    )


_VERSION_LINE = re.compile(r"^[ \t]*Version:[ \t]*(\S+)[ \t]*$", re.MULTILINE)


def _declared_version(
    kind: str, document: Mapping[str, Any], body: bytes
) -> str | None:
    """The version the connector declared, as the SDK publishes it.

    A tool or prompt stamps ``Version: x.y.z`` on its description
    (``SCION-CONNECTOR-CONTROL-R014.3``); a skill declares ``version`` in its front
    matter. Nothing is invented: a definition that declares none has no version of
    its own (``ARBORA-FLEET-R002.3``).
    """
    if kind == "skill":
        front = _front_matter(body)
        value = front.get("version")
        return value if isinstance(value, str) and value else None
    description = document.get("description")
    found = _VERSION_LINE.findall(description) if isinstance(description, str) else []
    return found[-1] if found else None


def _front_matter(body: bytes) -> Mapping[str, Any]:
    text = body.decode("utf-8", errors="replace")
    match = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", text, re.DOTALL)
    if match is None:
        return {}
    try:
        loaded = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return {}
    return loaded if isinstance(loaded, Mapping) else {}


#: The numeric part of a release version; a prerelease suffix orders no definition.
_RELEASE = re.compile(r"\d+\.\d+\.\d+")


def _version_fields(
    kind: str, document: Mapping[str, Any], body: bytes, release: str
) -> dict[str, str | None]:
    """The entry's own version, else the version of the verified release it came in."""
    declared = _declared_version(kind, document, body)
    numeric = _RELEASE.match(release)
    if declared is not None or numeric is None:
        return {"version": declared}
    return {"version": numeric.group(), "version_source": "release"}


def definitions_from_pack(
    connector: str, pack: Any, *, release: str = ""
) -> dict[str, VersionedDefinition]:
    """The versioned definitions of one captured pack, keyed ``kind:connector/name``.

    ``release`` is the version of the connector's verified release. An entry that
    declares no version takes it (ARBORA-FLEET-R002.10).
    """
    found: dict[str, VersionedDefinition] = {}
    for entry in pack.archive.entries:
        kind = _kind(entry)
        if kind not in _KINDS:
            continue
        body = _body(pack, entry)
        document = _json(body)
        schema = document.get("input_schema") or {}
        found[f"{kind}:{connector}/{entry.name}"] = parse_definition(
            {
                "kind": kind,
                "producer_id": f"{connector}/{entry.name}",
                **_version_fields(kind, document, body, release),
                "input_schema": schema,
                "output_schema": document.get("outputSchema"),
                "schema_digest": canonical_digest(schema),
                "body_digest": hashlib.sha256(body).hexdigest(),
            }
        )
    return found


def receipt_triples(receipt: DefinitionAdmissionReceipt) -> list[tuple[Any, ...]]:
    """The tenant graph triples of one receipt; no definition body is written."""
    node = f"urn:arbora:definition-admission:{canonical_digest(receipt.model_dump())}"
    triples: list[tuple[Any, ...]] = [
        (node, RDF_TYPE, f"{KG}DefinitionAdmissionReceipt")
    ]
    for name, value in receipt.model_dump().items():
        if value is not None:
            triples.append((node, f"{KG}{name}", (str(value),)))
    return triples


def admission_triples(
    tenant: str, connector: str, receipts: Sequence[DefinitionAdmissionReceipt]
) -> list[tuple[Any, ...]]:
    """What one admission leaves in the tenant graph (ARBORA-FLEET-R002.7).

    One receipt names every admitted definition of the connector with its version and
    schema digest. A definition whose schema changed, or that the engine decided about,
    has a receipt of its own with the old and the new version.
    """
    if not receipts:
        return []
    admitted = sorted(
        (r.definition_key, r.new_version, r.new_schema_digest) for r in receipts
    )
    whole = {
        "tenant": tenant,
        "producer_id": connector,
        "generation": max(r.generation for r in receipts),
        "definitions_digest": canonical_digest(admitted),
        "definitions": json.dumps(admitted, separators=(",", ":")),
    }
    node = f"urn:arbora:definition-admission:{canonical_digest(whole)}"
    triples: list[tuple[Any, ...]] = [
        (node, RDF_TYPE, f"{KG}DefinitionAdmissionReceipt")
    ]
    triples += [(node, f"{KG}{name}", (str(value),)) for name, value in whole.items()]
    for receipt in receipts:
        if receipt.decision_id is not None or _schema_changed(receipt):
            triples += receipt_triples(receipt)
    return triples


def _schema_changed(receipt: DefinitionAdmissionReceipt) -> bool:
    return receipt.old_schema_digest not in (None, receipt.new_schema_digest)


@dataclass
class DefinitionAdmission:
    """The admitted definition generation of one fleet, advanced by whole publishes."""

    #: The engine port: ``async skill_upgrade(tenant, SkillUpgradeQuestion)``.
    port: Any
    generation: DefinitionGeneration = field(default_factory=DefinitionGeneration)

    async def admit(
        self, tenant: str, connector: str, pack: Any, *, release: str = ""
    ) -> tuple[DefinitionAdmissionReceipt, ...]:
        """Admit every definition of ``pack`` or none; a refusal runs no import."""
        candidates = definitions_from_pack(connector, pack, release=release)
        decisions = {}
        assert self.generation.definitions is not None
        for key, candidate in candidates.items():
            prior = self.generation.definitions.get(key)
            if prior is not None and needs_decision(prior, candidate):
                decisions[key] = await self._decide(tenant, prior, candidate)
        # ``publish`` raises ``DefinitionRefused`` and leaves ``self.generation``.
        published, receipts = self.generation.publish(
            candidates, decisions, tenant=tenant
        )
        self.generation = published
        return receipts

    async def _decide(
        self, tenant: str, prior: VersionedDefinition, candidate: VersionedDefinition
    ) -> Any:
        question = SkillUpgradeQuestion(
            subject_id=candidate.producer_id,
            subject_kind=candidate.kind,
            previous_fields=_contract_fields(prior.input_schema),
            new_fields=_contract_fields(candidate.input_schema),
            claimed_previous_digest=prior.schema_digest,
            claimed_new_digest=candidate.schema_digest,
        )
        try:
            return await self.port.skill_upgrade(tenant, question)
        except AdmissionRefused as refusal:
            if refusal.code == "PRODUCER_UNAVAILABLE":
                raise DefinitionRefused(
                    "PRODUCER_UNAVAILABLE", refusal.detail
                ) from None
            raise DefinitionRefused(
                "SCHEMA_INCOMPATIBLE", {"engine_code": refusal.code}
            ) from None
