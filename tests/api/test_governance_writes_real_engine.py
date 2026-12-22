"""The process identity writes its records with the scope the real engine asks for."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.ops import engine_calls
from arbora.api.ops.engine_calls import PROCESS_SCOPE, engine_send_as_process
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from tests.access.test_approval_decision_real_engine import Runtime, _prepare
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT, TENANT_GRAPH


async def _write(stack: dict[str, Any]) -> Any:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    context = SimpleNamespace(
        caller=SimpleNamespace(tenant=TENANT),
        service_identity=False,
        operation_services=SimpleNamespace(runtime=runtime),
    )
    node = {"type": "ApprovalReceipt", "state": "open"}
    params = {
        "node_id": "approval-receipt:x",
        "properties_msgpack": msgpack.packb(node),
    }
    return await engine_send_as_process(context, "CreateNodeIfAbsent", params)


@pytest.mark.real_boot
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
@pytest.mark.spec("ARBORA-OPS-R918.10")
def test_the_engine_accepts_a_record_the_process_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def graph(_context: Any) -> str:
        return TENANT_GRAPH

    monkeypatch.setattr(engine_calls, "caller_dispatch_graph", graph)
    with _engine_process() as stack:
        assert asyncio.run(_write(stack)) is True


@pytest.mark.spec("ARBORA-OPS-R918.10")
def test_a_deployment_gives_the_process_the_scope_of_its_records() -> None:
    assert PROCESS_SCOPE in PROCESS_IDENTITY_ROLES
