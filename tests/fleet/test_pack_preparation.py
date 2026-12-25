"""One pure call checks a finished pack and derives what its import needs."""

from __future__ import annotations

import dataclasses
import gzip
from typing import Any

import pytest
from fastmcp import FastMCP
from scion_sdk.artifacts import delivered_pack as sdk
from scion_sdk.artifacts.served_pack import build_served_pack
from scion_sdk.ports.session import TransportEndpoint
from scion_sdk.transports.mcp import McpTransport

from arbora.api.domain.fleet.definitions import DefinitionRefused
from arbora.core.pack_digests import catalog_content_digest, live_tool_fingerprints
from arbora.fleet.definition_admission import definitions_from_pack
from arbora.fleet.pack_preparation import PackFacts, prepare

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.31")


async def _pack() -> Any:
    server: FastMCP[Any] = FastMCP("demo", version="1.0.0")

    @server.tool(annotations={"readOnlyHint": True})
    def demo_list(kind: str = "") -> str:
        """List the demo items."""
        return kind

    session = McpTransport().session(TransportEndpoint(in_process=server))
    async with session as opened:
        return await build_served_pack(opened, connector="demo-mcp")


def _raw(pack: Any) -> tuple[bytes, PackFacts]:
    document = sdk.pack_document(sdk.DeliveredPack(pack))
    facts = PackFacts("demo-mcp", sdk.document_pin(document), "1.0.0")
    return sdk.pack_file(document), facts


def _refused(raw: bytes, facts: PackFacts) -> sdk.DeliveredPackError:
    with pytest.raises(sdk.DeliveredPackError) as refusal:
        prepare(raw, facts)
    return refusal.value


async def test_the_result_is_what_each_single_step_gives() -> None:
    pack = await _pack()
    raw, facts = _raw(pack)
    ready = prepare(raw, facts)
    assert ready == prepare(raw, facts)
    assert ready.pack == pack and ready.connector == "demo-mcp"
    assert ready.definitions == definitions_from_pack("demo-mcp", pack, release="1.0.0")
    assert ready.content_digest == sdk.content_digest(pack)
    assert ready.catalog_digest == catalog_content_digest(pack)
    tools = live_tool_fingerprints(pack.archive.entries)
    assert tools and tools.items() <= ready.entry_digests.items()
    assert set(ready.entry_digests) == {e.uri for e in pack.archive.entries}
    assert ready.contract.observed_at_ms == 0
    assert ready.surfaces["surfaces"]["tools"]["count"] == 1


async def test_other_bytes_than_the_release_names_are_refused_unread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw, _ = _raw(await _pack())
    monkeypatch.setattr(
        "arbora.fleet.pack_preparation.read_pack_document",
        lambda _document: pytest.fail("the content was read"),
    )
    other = PackFacts("demo-mcp", "pack-sha256:" + "0" * 64)
    assert _refused(raw, other).code == "PACK_DIGEST_MISMATCH"


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (b"no json\n", "PACK_INVALID"),
        (b"[" * 200_000 + b"\n", "PACK_INVALID"),
        (b'{"schema": 99}\n', "PACK_FORMAT_UNKNOWN"),
        (b"0" * (sdk.MAX_DOCUMENT_BYTES + 1), "PACK_TOO_LARGE"),
    ],
    ids=["no-json", "nested-too-deep", "unknown-format", "too-large-unpacked"],
)
def test_a_document_that_is_no_pack_is_refused_by_code(
    document: bytes, code: str
) -> None:
    facts = PackFacts("demo-mcp", sdk.document_pin(document))
    assert _refused(gzip.compress(document, 1), facts).code == code


def test_the_text_of_a_foreign_pack_is_not_in_the_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(_document: bytes) -> Any:
        raise ValueError("password=hunter2")

    monkeypatch.setattr("arbora.fleet.pack_preparation.read_pack_document", broken)
    facts = PackFacts("demo-mcp", sdk.document_pin(b"{}\n"))
    refusal = _refused(sdk.pack_file(b"{}\n"), facts)
    assert str(refusal) == "PACK_INVALID: ValueError"


async def test_a_refused_definition_leaves_the_contract_to_report() -> None:
    raw, facts = _raw(await _pack())
    ready = prepare(raw, dataclasses.replace(facts, release=""))
    assert isinstance(ready.definitions, DefinitionRefused)
    assert ready.definitions.code == "DEFINITION_VERSION_REQUIRED"
    assert ready.contract.connector == "demo-mcp"


async def test_a_pack_of_data_resources_is_not_taken_under_another_name() -> None:
    pack = await _pack()
    entries = [*pack.archive.entries]
    entries[0] = entries[0].model_copy(update={"uri": f"contract://{pack.connector}"})
    archive = dataclasses.replace(pack.archive, entries=tuple(entries))
    raw, facts = _raw(dataclasses.replace(pack, archive=archive))
    renamed = dataclasses.replace(facts, connector="renamed-mcp")
    assert _refused(raw, renamed).code == "RESOURCE_URI_INVALID"
