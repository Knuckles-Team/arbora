"""A connector's finished pack is taken with one request and checked against its release."""

from __future__ import annotations

import json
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
from scion_sdk.runner.errors import ReleaseVerificationError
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
    pins = {"sha256:" + "0" * 64}
    assert await _take(_server(), pins, wheel) is None
    # Nothing is proven about a server without a release, so its pack is not taken.
    served = _server(pack_file(await _document()))
    assert await _take(served, (), wheel) is None
    with pytest.raises(DeliveredPackError, match="PACK_NOT_RECORDED"):
        await _take(served, pins, wheel)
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


def _published(document: bytes, connector: str) -> Any:
    """An index whose one wheel declares ``connector`` and brings the pack."""
    import base64
    import hashlib
    import zipfile

    from arbora.fleet.release_record import PackageIndex

    about, source = "demo-1.0.0.dist-info", "https://source.example.test/demo"
    entry = f"[scion_sdk.connector]\n{connector} = demo:connector\n"
    metadata = (
        "Metadata-Version: 2.1\nName: demo\nVersion: 1.0.0\n"
        f"Project-URL: Source, {source}\n"
        f"Project-URL: Commit, {source}/commit/{'a' * 40}\n"
    )
    files = {
        "demo/connector_pack.gz": pack_file(document),
        f"{about}/entry_points.txt": entry.encode(),
        f"{about}/METADATA": metadata.encode(),
    }
    record = f"{about}/RECORD,,\n"
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode()
        record += f"{name},sha256={digest.rstrip('=')},{len(data)}\n"
    files[f"{about}/RECORD"] = record.encode()

    class Index(PackageIndex):
        async def release(self, distribution: str, version: str) -> Any:
            return SimpleNamespace(name=(distribution, version), published_at=1)

        async def download_wheel(self, release: Any, target: Any) -> None:
            assert release.name == ("demo", "1.0.0")
            with zipfile.ZipFile(target, "w") as wheel:
                for name, data in files.items():
                    wheel.writestr(name, data)

    return Index()


async def test_the_recorder_reads_the_pack_out_of_the_published_wheel() -> None:
    from arbora.fleet.release_record import ReleaseRecorder

    document = await _document()
    recorder = ReleaseRecorder(index=_published(document, "demo-mcp"))
    served: Any = SimpleNamespace(distribution="demo", version="1.0.0")
    assert await recorder.pack_document(served) == document
    assert recorder.checked_digests(served) == frozenset()


async def test_a_wheel_with_the_pack_of_another_connector_is_refused_by_name() -> None:
    from arbora.fleet import release_record

    recorder = release_record.ReleaseRecorder(
        index=_published(await _document(), "other-mcp")
    )
    served: Any = SimpleNamespace(distribution="demo", version="1.0.0")
    with pytest.raises(DeliveredPackError, match="PACK_OWNER_MISMATCH"):
        await recorder.pack_document(served)
    with pytest.raises(release_record.ReleaseRecordRefused) as refused:
        await recorder._published(served)
    assert refused.value.code == "PACK_OWNER_MISMATCH"


class _Demo:
    """A server that shows the release of the package ``demo``."""

    async def list_resources(self) -> list[Any]:
        return [SimpleNamespace(uri="connector://release")]

    async def read_resource(self, _uri: str) -> str:
        return json.dumps(
            {"distribution": "demo", "version": "1.0.0", "content_sha256": "a" * 64}
        )


@pytest.mark.spec("ARBORA-HOST-R037.7")
@pytest.mark.parametrize("way", ["prove", "admit"])
async def test_the_status_names_both_owners_of_a_pack_that_does_not_fit(
    way: str,
) -> None:
    from arbora.fleet.configured_fleet import ConfiguredView
    from arbora.fleet.release_gate import ReleaseGate
    from arbora.fleet.release_record import ReleaseRecorder
    from arbora.fleet.server_registry import install_registry_view, record_refusal

    async def none(*_asked: Any) -> frozenset[str]:
        return frozenset()

    install_registry_view(ConfiguredView({}))
    recorder = ReleaseRecorder(index=_published(await _document(), "other-mcp"))
    pins: Any = SimpleNamespace(pinned_digests=none)
    gate = ReleaseGate(recorder, none, none, pins)
    with pytest.raises(ReleaseVerificationError, match="RELEASE_PIN_MISSING"):
        await getattr(gate, way)(_Demo(), "other-mcp")
    told = record_refusal("other-mcp")["record_refused"]
    assert told.startswith("PACK_OWNER_MISMATCH: ")
    assert "'demo-mcp'" in told and "'other-mcp'" in told
