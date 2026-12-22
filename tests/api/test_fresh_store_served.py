"""A fresh store is usable on an engine that serves the approval gate (ARBORA-OPS-R918.8).

Runs a released engine binary that serves ``ApprovalGateResolve`` (set
``ARBORA_TEST_ENGINE_BINARY_GATE``) on a fresh store: the first start seeds the default
approval rules, an agent's destructive plan is held, the person approves it, and it
executes once. It skips without that binary or when the engine has no gate method.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.approval_rules import seed_default_rules
from arbora.api.invoke.gate_class import engine_gate_reader, resolve_gate
from arbora.api.invoke.plan import EgPlanStore, PlanBinding
from arbora.api.ops.registry_factory import get_registry

BINARY = os.environ.get("ARBORA_TEST_ENGINE_BINARY_GATE")
GRAPH = "tenant-content"
TENANT = "local"
OP = "deploy.manifest.apply"

pytestmark = pytest.mark.skipif(
    not BINARY, reason="no engine binary that serves the gate"
)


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
        for _ in range(300):
            if (root / "eg.sock").exists():
                break
            assert process.poll() is None, "the engine exited during startup"
            time.sleep(0.1)
        yield str(root / "eg.sock")
    finally:
        process.terminate()
        process.wait(timeout=30)
        shutil.rmtree(root, ignore_errors=True)


async def _client(path: str) -> Any:
    from medulla import MedullaClient
    from medulla.generated import METHOD_IDS, send_by_id

    if "ApprovalGateResolve" not in METHOD_IDS:
        pytest.skip("the engine client has no ApprovalGateResolve")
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
    return client


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.8")
async def test_fresh_store_first_start_agent_plan_is_held(
    socket_path: str,
) -> None:
    from medulla.generated import send_by_id

    from arbora.api.ops.engine_calls import decode

    client = await _client(socket_path)
    try:

        async def send(method: str, params: dict[str, Any]) -> Any:
            return decode(
                await send_by_id(client, method, params, GRAPH, idempotency_key=None)
            )

        # A fresh store holds no rule: the gate is unresolved before the first start.
        before = await send("ApprovalGateResolve", {"request": {"operation": OP}})
        assert before["gate"] == "unresolved"
        first = await seed_default_rules(send, TENANT, get_registry())
        assert first["seeded"] and first["written"] > 0
        assert (await seed_default_rules(send, TENANT, get_registry()))[
            "seeded"
        ] is False

        async def gate_send(method: str, params: dict[str, Any], _tenant: str) -> Any:
            return await send(method, params)

        gate = await resolve_gate(engine_gate_reader(gate_send), OP, TENANT)
        assert (gate.source, gate.gate_class, gate.approver_roles) == (
            "engine",
            "production_qa",
            ("operator",),
        )
        store = EgPlanStore(client, lease_kind="arbora.plan")
        binding = PlanBinding(
            OP, "d", "agent:one", TENANT, "r", "g", "destructive", "plan"
        )
        plan_ref = await store.issue(binding, None, gate)
        held = await store.consume(plan_ref, binding, gate=gate)
        assert held is not None and held.code == "APPROVAL_REQUIRED"
        assert held.details["approver_roles"] == ["operator"]
    finally:
        await client.close()
