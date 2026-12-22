"""The two inventory queries on a real engine that holds two machines."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.api.ops import engine_calls, inventory
from arbora.api.ops.registry_factory import get_registry
from arbora.core.sparql_terms import term_text
from tests.access.test_approval_decision_real_engine import OWNER, Runtime, _prepare
from tests.api.test_inventory_ops import (
    CORE,
    MACHINE,
    PART,
    SECOND_MACHINE,
    SNAPSHOT,
    STORED,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT, TENANT_GRAPH

SCOPES = ("kg:read", "kg:write", "query:unified", "node:read", "node:write")

#: What the engine's own rules for a machine and a processor ask for beside the stored facts.
REQUIRED = "\n".join(
    [
        f'<{machine}> <{CORE}{name}> "{value}" .'
        for machine in (MACHINE, SECOND_MACHINE)
        for name, value in (
            ("machineKey", machine.removeprefix("urn:machine:")),
            ("machineLifecycleState", "active"),
        )
    ]
    + [f"<{PART}> a <{CORE}CentralProcessor> ."]
    + [
        f"<{PART}> <{CORE}{name}> {value} ."
        for name, value in (("socketIndex", 0), ("coreCount", 8), ("threadCount", 16))
    ]
)


async def _journey(stack: dict[str, Any]) -> None:
    from medulla.generated import send_by_id

    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    async with runtime.as_principal(OWNER, *SCOPES) as client:
        await send_by_id(
            client,
            "ApplyMutation",
            {
                "event_type": "sparql_update",
                "query": f"INSERT DATA {{ {STORED}\n{REQUIRED} }}",
            },
            TENANT_GRAPH,
            idempotency_key=uuid.uuid4().hex,
        )
        claims = runtime.claims(OWNER, SCOPES)
        context = SimpleNamespace(
            caller=SimpleNamespace(tenant=TENANT, engine_claims=claims),
            client=client,
            idempotency_key=None,
            services={},
        )
        describe = get_registry()["inventory.describe"]
        for machine in ("alpha", MACHINE):
            found = await inventory.handle_inventory_describe(
                context, {"machine": machine}, describe
            )
            assert (found["machine_iri"], found["name"]) == (MACHINE, "alpha")
            assert "EPYC" in found["markdown"]
        for after, expected in (
            (None, {(MACHINE, MACHINE), (MACHINE, PART), (MACHINE, SNAPSHOT)}),
            (MACHINE, {(SECOND_MACHINE, SECOND_MACHINE)}),
        ):
            answer = await engine_calls.engine_send(
                context, "Sparql", {"query": inventory.machines_query(after, 1)}
            )
            assert {
                tuple(str(term_text(cell)) for cell in row[:2])
                for row in answer["rows"]
            } == expected


@pytest.mark.real_boot
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
@pytest.mark.spec("ARBORA-OPS-R959.11")
@pytest.mark.spec("ARBORA-OPS-R961")
def test_both_queries_answer_on_a_real_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    async def graph(_context: Any) -> str:
        return TENANT_GRAPH

    monkeypatch.setattr(engine_calls, "caller_dispatch_graph", graph)
    with _engine_process() as stack:
        try:
            asyncio.run(_journey(stack))
        except EngineResponseError as refused:
            pytest.fail(f"{refused}\n{stack['logs']()}")
