"""Several writers of one release at the real engine (ARBORA-HOST-R037.6)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import msgpack
import pytest
from medulla import MedullaClient
from medulla.generated import send_by_id
from scion_sdk.manifest.release_digest import wheel_release_evidence

from arbora.fleet.release_record import (
    PackageIndex,
    ReleaseRecorder,
    ReleaseRecordRefused,
)
from tests.access.test_approval_decision_real_engine import Runtime, _prepare
from tests.fleet.test_release_record import (
    DISTRIBUTION,
    VERSION,
    FakeIndex,
    build_wheel,
    serving,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    TENANT_GRAPH,
    _index_source_commit,
    _process_connection,
    _send_release_request,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-HOST-R037.6"),
]
OTHER = "9.9"
WRITERS = 12


class _Arbora:
    """One arbora process as the engine sees it: its own connection and recorder."""

    def __init__(self, client: Any, index_url: str) -> None:
        self.client = client
        self.recorder = ReleaseRecorder(PackageIndex(index_url))

    async def send(self, request: dict[str, Any]) -> Any:
        return await _send_release_request(self.client, request)

    async def index(self, source: Any) -> None:
        await _index_source_commit(self.client, source, TENANT_GRAPH)

    async def record(self, wheel: Path) -> dict[str, Any]:
        served = wheel_release_evidence(wheel)
        return dict(await self.recorder.record(served, self.send, self.index))


async def _held(client: Any, version: str) -> dict[str, Any]:
    """What the engine holds of the release."""
    params = {"node_ids": [f"release:{DISTRIBUTION}:{version}"]}
    ((_, body),) = await send_by_id(
        client, "GetNodePropertiesBatch", params, TENANT_GRAPH
    )
    record = msgpack.unpackb(body, raw=False)["release_record"]
    return dict(json.loads(record) if isinstance(record, str) else record)


async def _code(call: Any) -> str:
    try:
        await call
    except ReleaseRecordRefused as refused:
        return refused.code
    return ""


async def _scenario(stack: dict[str, Any], wheel: Path, url: str) -> None:
    await _prepare(Runtime(stack), stack["signer_key"])
    where = _process_connection(stack["socket_path"], stack["secret"])
    clients = [await MedullaClient.connect(**where) for _ in range(WRITERS)]
    try:
        arboras = [_Arbora(client, url) for client in clients]
        await _the_engine_alone(arboras, wheel)
        reports = await asyncio.gather(*(each.record(wheel) for each in arboras))
        node = f"release:{DISTRIBUTION}:{VERSION}"
        assert reports == [{"state": "recorded", "release": node}] * WRITERS
        assert (await _held(clients[0], VERSION))["version"] == VERSION
    finally:
        for client in clients:
            await client.close()


async def _the_engine_alone(arboras: list[_Arbora], wheel: Path) -> None:
    """What the engine says to equal writes of one moment, without arbora's part."""
    first = arboras[0]
    checked = await first.recorder._published(wheel_release_evidence(wheel))
    await first.index(checked.source)
    request = {**checked.request, "version": OTHER}
    codes = await asyncio.gather(*(_code(each.send(request)) for each in arboras))
    print("equal writes at one moment:", codes)
    assert set(codes) <= {"", "RELEASE_SEALED"} and "" in codes
    held = await _held(first.client, OTHER)
    assert held["artifact_digests"] == request["artifact_digests"]
    # Asked again, the engine compares: the same is done, another is refused by name.
    assert await _code(first.send(request)) == ""
    changed = {**request, "artifact_digests": ["sha256:" + "0" * 64]}
    assert await _code(first.send(changed)) == "RELEASE_VERSION_TAKEN"
    assert await _held(first.client, OTHER) == held


def test_equal_writes_of_one_moment_end_in_one_record(tmp_path: Path) -> None:
    wheel = build_wheel(tmp_path)
    with serving(FakeIndex(wheel)) as index, _engine_process() as stack:
        asyncio.run(_scenario(stack, wheel, index.url))
