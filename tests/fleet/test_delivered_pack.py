"""A connector's finished pack is taken with one request and checked against its release."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP
from fastmcp.resources import BinaryResource
from pydantic import AnyUrl
from scion_sdk.artifacts.delivered_pack import (
    PACK_URI,
    DeliveredPack,
    DeliveredPackError,
    content_digest,
    document_pin,
    pack_document,
    pack_file,
)
from scion_sdk.artifacts.served_pack import build_served_pack
from scion_sdk.ports.session import TransportEndpoint
from scion_sdk.transports.mcp import McpTransport

from arbora.fleet.delivered import delivered_pack

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.27")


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


def _session(server: FastMCP[Any]) -> Any:
    return McpTransport().session(TransportEndpoint(in_process=server))


async def _document(tool: str = "demo_list") -> bytes:
    async with _session(_server(tool=tool)) as session:
        pack = await build_served_pack(session, connector="demo-mcp")
    return pack_document(DeliveredPack(pack))


class _Wheel:
    def __init__(self, document: bytes | None = None) -> None:
        self.document, self.asked = document, 0

    async def __call__(self) -> bytes | None:
        self.asked += 1
        return self.document


async def _take(server: Any, pins: Any, wheel: Any, name: str = "demo-mcp") -> Any:
    async with _session(server) as session:
        return await delivered_pack(name, session, pins, wheel)


async def test_the_served_pack_equals_the_one_that_a_live_read_gives() -> None:
    document, wheel = await _document(), _Wheel()
    server = _server(pack_file(document))
    pins = {"sha256:" + "0" * 64, document_pin(document)}
    taken = await _take(server, pins, wheel)
    other = await _take(server, pins, wheel, "renamed-mcp")
    async with _session(server) as session:
        read = await build_served_pack(session, connector="demo-mcp")
        renamed = await build_served_pack(session, connector="renamed-mcp")
    assert taken.archive == read.archive and wheel.asked == 0
    assert content_digest(other) == content_digest(renamed)


async def test_the_wheel_gives_the_pack_that_the_server_does_not_give() -> None:
    document = await _document()
    wheel = _Wheel(document)
    taken = await _take(_server(), {document_pin(document)}, wheel)
    assert taken.connector == "demo-mcp" and wheel.asked == 1


async def test_a_release_without_a_pack_is_read_from_the_server() -> None:
    wheel = _Wheel()
    assert await _take(_server(), {"sha256:" + "0" * 64}, wheel) is None
    assert wheel.asked == 0


@pytest.mark.parametrize(
    ("served", "in_wheel", "code"),
    [
        ("demo_other", "demo_list", "PACK_DIGEST_MISMATCH"),
        (None, "demo_other", "PACK_DIGEST_MISMATCH"),
        (None, None, "PACK_NOT_DELIVERED"),
        ("", "demo_list", "PACK_INVALID"),
    ],
)
async def test_another_pack_is_refused_by_name_and_replaced_by_nothing(
    served: str | None, in_wheel: str | None, code: str
) -> None:
    pins = {document_pin(await _document())}
    packed = None
    if served is not None:
        packed = pack_file(await _document(served)) if served else b"no pack"
    wheel = _Wheel(await _document(in_wheel) if in_wheel else None)
    with pytest.raises(DeliveredPackError) as refused:
        await _take(_server(packed), pins, wheel)
    assert refused.value.code == code
    assert wheel.asked == (served is None)


def test_the_refusal_keeps_its_name_in_the_report() -> None:
    from arbora.fleet.onboarding_steps import (
        PACK_STEP,
        OnboardingStepRefused,
        failure_state,
        onboarding_step,
    )

    with pytest.raises(OnboardingStepRefused) as refused, onboarding_step(PACK_STEP):
        raise DeliveredPackError("PACK_DIGEST_MISMATCH", "another pack")
    state = failure_state({}, refused.value)
    assert state == ("pack_refused", "PACK_DIGEST_MISMATCH")


async def test_the_recorder_reads_the_pack_out_of_the_published_wheel(
    monkeypatch: Any, tmp_path: Any
) -> None:
    import zipfile

    from arbora.fleet.release_record import PackageIndex, ReleaseRecorder

    document = await _document()

    class Index(PackageIndex):
        async def release(self, distribution: str, version: str) -> Any:
            return (distribution, version)

        async def download_wheel(self, release: Any, target: Any) -> None:
            assert release == ("demo", "1.0.0")
            with zipfile.ZipFile(target, "w") as wheel:
                wheel.writestr("demo/connector_pack.gz", pack_file(document))

    recorder = ReleaseRecorder(index=Index())
    served: Any = SimpleNamespace(distribution="demo", version="1.0.0")
    assert await recorder.pack_document(served) == document
    assert recorder.checked_digests(served) == frozenset()
