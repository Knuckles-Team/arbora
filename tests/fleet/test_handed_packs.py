"""The first handshake of a start brings the finished pack; the onboarding needs no session."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp.resources import BinaryResource
from pydantic import AnyUrl
from scion_sdk.artifacts.delivered_pack import (
    PACK_URI,
    DeliveredPack,
    document_pin,
    pack_document,
    pack_file,
)
from scion_sdk.artifacts.served_pack import build_served_pack
from scion_sdk.ports.session import TransportEndpoint
from scion_sdk.transports.mcp import McpTransport

from arbora.fleet import onboarding as onboarding_module
from arbora.fleet.handed_packs import HandedPacks
from arbora.fleet.onboarding import FleetOnboarding
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.onboarding_steps import OnboardingStepRefused, failure_state

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.30")

ENDPOINT = FleetEndpoint("demo-mcp", "http://demo.invalid/mcp")
EVIDENCE = json.dumps(
    {"distribution": "demo-mcp", "version": "1.0.0", "content_sha256": "a" * 64}
)


def _server(packed: bytes | None = None, tool: str = "demo_list") -> FastMCP[Any]:
    server: FastMCP[Any] = FastMCP("demo", version="1.0.0")

    @server.tool(name=tool, annotations={"readOnlyHint": True})
    def listed() -> str:
        """List the demo items."""
        return ""

    if packed is not None:
        server.add_resource(
            BinaryResource(uri=AnyUrl(PACK_URI), name=PACK_URI, data=packed)
        )
    return server


async def _document(tool: str = "demo_list") -> bytes:
    endpoint = TransportEndpoint(in_process=_server(tool=tool))
    async with McpTransport().session(endpoint) as session:
        return pack_document(
            DeliveredPack(await build_served_pack(session, connector="demo-mcp"))
        )


async def _shaken(server: FastMCP[Any], *, wanted: bool = True) -> HandedPacks:
    packs = HandedPacks()
    packs.wanted = wanted
    async with Client(server) as client:
        packs.keep("demo-mcp", EVIDENCE, await packs.ask("demo-mcp", client.session))
    return packs


def _onboarding(packs: HandedPacks, pins: set[str], monkeypatch: Any) -> Any:
    monkeypatch.setattr(onboarding_module, "proven_evidence", lambda _name: EVIDENCE)
    monkeypatch.setattr(
        "arbora.fleet.release_proof.proven_report", lambda _evidence: {"verified": True}
    )
    recorder = SimpleNamespace(checked_digests=lambda _served: frozenset(pins))
    nothing: Any = None
    return FleetOnboarding(
        engine=SimpleNamespace(),
        session=SimpleNamespace(),
        declarations=nothing,
        action_policies=nothing,
        release_recorder=recorder,
        handed=packs,
    )


async def test_the_onboarding_takes_the_pack_of_the_handshake_without_a_session(
    monkeypatch: Any,
) -> None:
    document = await _document()
    packs = await _shaken(_server(pack_file(document)))
    onboarding = _onboarding(packs, {document_pin(document)}, monkeypatch)
    release, pack, evidence = await onboarding._captured(ENDPOINT, auth=None)
    assert evidence == EVIDENCE
    assert release == {"verified": True} and pack.connector == "demo-mcp"
    assert packs.take("demo-mcp", EVIDENCE) is None  # it is given once


async def test_another_pack_than_the_one_of_the_release_is_refused(
    monkeypatch: Any,
) -> None:
    packs = await _shaken(_server(pack_file(await _document("demo_other"))))
    pins = {document_pin(await _document())}
    with pytest.raises(OnboardingStepRefused) as refused:
        await _onboarding(packs, pins, monkeypatch)._captured(ENDPOINT, auth=None)
    assert failure_state({}, refused.value) == ("pack_refused", "PACK_DIGEST_MISMATCH")


async def test_only_a_wanted_pack_of_the_same_evidence_is_handed_on() -> None:
    packed = pack_file(await _document())
    assert (await _shaken(_server(packed), wanted=False)).take(
        "demo-mcp", EVIDENCE
    ) is None
    assert (await _shaken(_server())).take("demo-mcp", EVIDENCE) is None
    assert (await _shaken(_server(packed))).take("demo-mcp", "{}") is None


def test_the_kept_files_stay_below_the_bound() -> None:
    packs = HandedPacks(max_bytes=10)
    for name in ("one", "two", "three"):
        packs.keep(name, EVIDENCE, b"12345")
    taken = [packs.take(name, EVIDENCE) for name in ("one", "two", "three")]
    assert taken == [None, b"12345", b"12345"]
