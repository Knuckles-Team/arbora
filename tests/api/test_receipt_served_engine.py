"""The receipt is issued and spent once against a real released engine (ARBORA-OPS-R070.1).

The released engine binary serves the node methods the receipt rests on
(``CreateNodeIfAbsent``, ``CompareAndSetNodeFields``, ``GetNodePropertiesBatch``), so a
double cannot stand in for them here. The test runs the binary the deployment pins, in
its isolated local mode on a private socket. It skips when no binary is configured.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from tests.api import test_generic_approval_receipt as fake

BINARY = os.environ.get("ARBORA_TEST_ENGINE_BINARY") or shutil.which("medulla-server")
GRAPH = "tenant-content"

pytestmark = pytest.mark.skipif(not BINARY, reason="no released engine binary")


@pytest.fixture
def socket_path() -> Iterator[str]:
    root = Path(tempfile.mkdtemp(prefix="eg-", dir="/tmp"))
    process = subprocess.Popen(
        [
            str(BINARY),
            "--auth-mode",
            "none",
            "--socket-path",
            str(root / "eg.sock"),
            "--persist-dir",
            str(root / "store"),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            if (root / "eg.sock").exists():
                break
            if process.poll() is not None:
                raise AssertionError("the engine exited during startup")
            time.sleep(0.1)
        yield str(root / "eg.sock")
    finally:
        process.terminate()
        process.wait(timeout=20)
        shutil.rmtree(root, ignore_errors=True)


async def _engine(path: str) -> Any:
    from medulla import MedullaClient
    from medulla.generated import send_by_id

    client = await MedullaClient.connect(
        socket_path=path, auth_mode="none", graph_name=GRAPH
    )
    await send_by_id(
        client,
        "CreateGraph",
        {"graph_name": GRAPH, "graph_type": "Team"},
        GRAPH,
        idempotency_key=None,
    )
    leases = fake.Leases.checked(fake._now, fake.PEOPLE)
    await leases.put("t1")
    served: Any = client
    served.control_leases = leases
    return served


def _anonymous_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """The isolated engine takes no credential, so the verified-context carrier is off.

    Only the carrier is bypassed; the node methods under test run on the engine itself.
    """
    import contextlib

    from arbora.api.ops import engine_calls

    monkeypatch.setattr(
        engine_calls, "client_scope", lambda *_a: contextlib.nullcontext()
    )


def _asked(client: Any, monkeypatch: pytest.MonkeyPatch, who: str) -> Any:
    host = client.control_leases.check.host
    return fake._ctx(client, monkeypatch, who, "t1", host)


def _code(raised: pytest.ExceptionInfo[OperationRefused]) -> str:
    return raised.value.code


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_issue_spend_and_a_second_spend_on_a_released_engine(
    socket_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = await _engine(socket_path)
    _anonymous_transport(monkeypatch)
    try:
        approver = _asked(client, monkeypatch, "human:ann")
        issued = await fake._issue(approver)
        assert len(issued["receipt_digest"]) == 64
        executor = _asked(client, monkeypatch, "service:heal-runner")
        spent = await fake._spend(executor, issued["receipt_digest"])
        assert spent["receipt_digest"] == issued["receipt_digest"]
        with pytest.raises(OperationRefused) as again:
            await fake._spend(executor, issued["receipt_digest"])
        assert _code(again) == "PLAN_CONSUMED"
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_two_concurrent_spends_have_exactly_one_winner(
    socket_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = await _engine(socket_path)
    _anonymous_transport(monkeypatch)
    try:
        approver = _asked(client, monkeypatch, "human:ann")
        digest = (await fake._issue(approver))["receipt_digest"]
        executor = _asked(client, monkeypatch, "service:heal-runner")
        outcomes = await asyncio.gather(
            *(fake._spend(executor, digest) for _ in range(4)),
            return_exceptions=True,
        )
        wins = [o for o in outcomes if isinstance(o, dict)]
        losses = [o for o in outcomes if isinstance(o, OperationRefused)]
        assert len(wins) == 1 and len(losses) == 3
        assert {loss.code for loss in losses} == {"PLAN_CONSUMED"}
    finally:
        await client.close()
