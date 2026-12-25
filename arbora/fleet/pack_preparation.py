"""Everything about a finished pack that depends on its bytes alone (ARBORA-FLEET-R041.31).

``prepare`` is one pure call: the file as the connector or its wheel gave it goes in, the
checked pack with its digests, definitions and contract comes out. It is the one place
that unpacks, checks and digests a pack. It uses no event loop and no state, so the caller
runs it in a thread and the other answers go on meanwhile. What needs the engine stays
with the caller: the attest, the current head and the context of the import.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from scion_sdk.artifacts.delivered_pack import (
    DeliveredPackError,
    content_digest,
    document_pin,
    read_pack_document,
    read_pack_file,
)
from scion_sdk.artifacts.served_pack import pack_named
from scion_sdk.ports.errors import MalformedArtifactError
from scion_sdk.ports.sink import CapturedConnectorPack

from arbora.api.domain.fleet.definitions import DefinitionRefused, VersionedDefinition
from arbora.core.pack_digests import catalog_content_digest, entry_digests
from arbora.fleet.connect_contract import ConnectContract, contract_from_pack
from arbora.fleet.declarations import pack_declaration
from arbora.fleet.definition_admission import definitions_from_pack
from arbora.fleet.pack_statement import pack_tools
from arbora.fleet.surfaces import pack_surface_report
from arbora.fleet.tool_rows import tools_digest

__all__ = ["PackFacts", "PreparedPack", "prepare"]

#: What the content of a foreign pack can cause while it is read.
_UNREADABLE: Final = (
    ValueError,
    TypeError,
    AttributeError,
    LookupError,
    RecursionError,
)


@dataclass(frozen=True, slots=True)
class PackFacts:
    """What the proven release says about its pack."""

    connector: str
    #: The entry of the release record that names the pack, with the digest of its bytes.
    pin: str
    #: The version of the release; a definition without one of its own takes it.
    release: str = ""


@dataclass(frozen=True, slots=True)
class PreparedPack:
    """One checked pack and all that follows from its bytes."""

    connector: str
    pack: CapturedConnectorPack
    #: The versioned definitions, or why they cannot be admitted. The contract and the
    #: surfaces of such a pack are reported before the caller raises the refusal.
    definitions: Mapping[str, VersionedDefinition] | DefinitionRefused
    #: ``observed_at_ms`` is 0: the caller says when it saw the pack.
    contract: ConnectContract
    surfaces: Mapping[str, Any]
    declaration: Mapping[str, Any] | None
    content_digest: str
    catalog_digest: str
    tools_digest: str
    #: The engine's digest of each entry by its address.
    entry_digests: Mapping[str, str]


def prepare(raw: bytes, facts: PackFacts) -> PreparedPack:
    """Check ``raw`` against the proven release and derive what its import needs.

    Raises:
        DeliveredPackError: ``PACK_TOO_LARGE``, ``PACK_INVALID``,
            ``PACK_DIGEST_MISMATCH``, ``PACK_FORMAT_UNKNOWN`` or
            ``RESOURCE_URI_INVALID``; nothing else for what the bytes hold.
    """
    try:
        return _prepared(raw, facts)
    except DeliveredPackError:
        raise
    except _UNREADABLE as fault:
        # The text of such a fault can hold the content, so only its kind is told.
        raise DeliveredPackError("PACK_INVALID", type(fault).__name__) from None


def _prepared(raw: bytes, facts: PackFacts) -> PreparedPack:
    document = read_pack_file(raw)
    # The bytes are compared before anything in them is read.
    if document_pin(document) != facts.pin:
        raise DeliveredPackError(
            "PACK_DIGEST_MISMATCH", "the pack is not the one of the release"
        )
    pack = _named(read_pack_document(document).pack, facts.connector)
    return PreparedPack(
        connector=facts.connector,
        pack=pack,
        definitions=_definitions(facts, pack),
        contract=contract_from_pack(facts.connector, pack, observed_at_ms=0),
        surfaces=pack_surface_report(pack),
        declaration=pack_declaration(facts.connector, pack),
        content_digest=content_digest(pack),
        catalog_digest=catalog_content_digest(pack),
        tools_digest=tools_digest(pack_tools(pack)),
        entry_digests=entry_digests(pack.archive.entries),
    )


def _named(pack: CapturedConnectorPack, connector: str) -> CapturedConnectorPack:
    try:
        return pack_named(pack, connector)
    except MalformedArtifactError:
        raise DeliveredPackError(
            "RESOURCE_URI_INVALID",
            "the pack declares data resources and is of a connector with another name",
        ) from None


def _definitions(
    facts: PackFacts, pack: CapturedConnectorPack
) -> Mapping[str, VersionedDefinition] | DefinitionRefused:
    try:
        return definitions_from_pack(facts.connector, pack, release=facts.release)
    except DefinitionRefused as refusal:
        return refusal
