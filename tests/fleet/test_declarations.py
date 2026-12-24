"""Arbora reads a connector's mappings from ``connector://resources`` only (ARBORA-FLEET-R041.13)."""

from __future__ import annotations

import asyncio
import json
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.artifacts.resources import ResourceArtifactKind
from scion_sdk.contracts import ServerIdentity

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.research import _require_declared_mappings
from arbora.fleet import declarations
from arbora.fleet.declarations import Declarations
from arbora.fleet.onboarding_capture import pack_declaration


class _Listing:
    async def list_resources(self):
        return [
            SimpleNamespace(uri=u, name="given by the server")
            for u in (
                "connector://resources",
                "ontology://x",
                "data://live",
                "manifest://connector",
            )
        ]

    async def read_resource(self, _uri):
        return "{}"


@pytest.mark.spec("ARBORA-FLEET-R041.11")
def test_capture_lists_the_declaration_and_not_a_manifest() -> None:
    listed = asyncio.run(
        ResourceArtifactKind().list_entries(
            _Listing(), ServerIdentity(name="web", version="1")
        )
    )
    # SDK 0.5.9 admits ``data`` as a pack resource scheme, so live data is kept.
    assert [r.uri for r in listed] == [
        "connector://resources",
        "ontology://x",
        "data://live",
    ]
    # Hosts read the declaration by its address, whatever name the server gives it.
    assert listed[0].name == "connector://resources"


async def _capture(declaration: object) -> Any:
    """Capture a live in-process MCP server through the real SDK 0.5 pack path."""
    from fastmcp import FastMCP
    from scion_sdk.artifacts.served_pack import build_served_pack
    from scion_sdk.ports.session import TransportEndpoint
    from scion_sdk.transports.mcp import McpTransport

    from arbora.fleet.onboarding_capture import _PacedSession

    server: FastMCP[object] = FastMCP("web-mcp", version="1.0.0")

    @server.resource("connector://resources", mime_type="application/json")
    def resources() -> str:
        return json.dumps(declaration)

    @server.resource("ontology://web-mcp/web.ttl", mime_type="text/turtle")
    def ontology() -> str:
        return "@prefix ex: <https://example.org/> . ex:Document a ex:Class ."

    async with McpTransport().session(TransportEndpoint(in_process=server)) as session:
        return await build_served_pack(_PacedSession(session, 0.0), connector="web-mcp")


def _pack(body: object) -> Any:
    return asyncio.run(_capture(body))


@pytest.mark.spec("ARBORA-FLEET-R041.15")
def test_sdk_pack_declaration_is_read_from_its_archive_section() -> None:
    """G1: an SDK 0.5 pack's entry body is a PackSection, not bytes."""
    from medulla.generated.connector_pack import PackSection

    declared = {"schema_mappings": {"Document": {}}, "sources": []}
    pack = _pack(declared)
    (entry,) = [
        e for e in pack.archive.entries if str(e.uri) == "connector://resources"
    ]
    assert isinstance(entry.body, PackSection)
    held = Declarations()
    held.remember("web-mcp", pack_declaration("web-mcp", pack))
    assert held.declaration_of("web-mcp") == declared
    held.remember("web-mcp", None)
    assert held.declaration_of("web-mcp") is None


@pytest.mark.spec("ARBORA-FLEET-R123")
def test_a_new_pack_counts_with_its_own_effects_from_the_first_moment() -> None:
    held = Declarations()
    take = partial(held.take_over, "web-mcp", declaration=None)
    take(deployed="one", effects={"wipe": "read_only"})
    assert held.effect_class("web-mcp", "wipe") == "read_only"
    take(deployed="two", effects={"wipe": "irreversible"})
    assert held.deployed_pack("web-mcp") == "two"
    assert held.effect_class("web-mcp", "wipe") == "irreversible"
    held.forget("web-mcp")
    held.remember_deployed("web-mcp", "three")  # nothing of the old pack comes back
    assert held.effect_class("web-mcp", "wipe") is None


@pytest.mark.spec("ARBORA-FLEET-R041.15")
def test_a_section_that_does_not_match_its_digest_is_refused() -> None:
    pack = _pack({"schema_mappings": {}})
    (entry,) = [
        e for e in pack.archive.entries if str(e.uri) == "connector://resources"
    ]
    tampered = SimpleNamespace(data=b"x" * len(pack.archive.data))
    with pytest.raises(ValueError, match="digest mismatch"):
        declarations.entry_bytes(tampered, entry)


@pytest.mark.spec("ARBORA-FLEET-R041.13")
def test_research_mappings_resolve_from_the_captured_declaration() -> None:
    held = Declarations()
    of = partial(pack_declaration, "web-mcp")
    held.remember("web-mcp", of(_pack({"schema_mappings": {"Document": {}}})))
    _require_declared_mappings(held, "web-mcp")  # Document declared
    # The engine chunks and enriches, so only the Document mapping is required.
    held.remember("web-mcp", of(_pack({"schema_mappings": {"Chunk": {}}})))
    with pytest.raises(OperationRefused):
        _require_declared_mappings(held, "web-mcp")
    held.remember("web-mcp", None)
    _require_declared_mappings(held, "web-mcp")  # not captured: the engine decides
    _require_declared_mappings(None, "web-mcp")  # no fleet: the engine decides
    assert held.declared_mapping("web-mcp", "Document") is None


@pytest.mark.spec("ARBORA-FLEET-R041.15")
def test_sdk_pack_ontology_bodies_are_read_from_the_archive() -> None:
    from arbora.fleet.access_contracts import pack_ontology_resources

    pack = _pack({"schema_mappings": {}})
    ((uri, text),) = pack_ontology_resources(pack)
    assert uri == "ontology://web-mcp/web.ttl"
    assert text.startswith("@prefix ex:")
