"""The attached databases of a use case, read by a real engine (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from tests.access.test_approval_decision_real_engine import (
    AGENT,
    TENANT_GRAPH,
    Runtime,
    _prepare,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.scenarios._use_case_sources import ENGINE_ROOTS, QUERIES, attach, fill
from tests.scenarios._use_case_systems import Systems
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-ACCEPTANCE-R007"),
]


async def _read(runtime: Runtime, method: str, params: Any) -> Any:
    from medulla.generated import send_by_id

    async with runtime.as_principal(AGENT, "federation:read", "kg:read") as client:
        return await send_by_id(client, method, params, TENANT_GRAPH)


def _told(answer: Any) -> str:
    held = answer.model_dump(mode="json") if hasattr(answer, "model_dump") else answer
    return json.dumps(held, default=str)


def test_two_databases_answer_one_question_in_place(tmp_path: Path) -> None:
    first, second = Systems("first"), Systems("second")
    fill(tmp_path, first)

    async def ask(runtime: Runtime) -> str:
        method = "QueryForeignColumns"
        read = [await _read(runtime, method, q) for q in QUERIES]
        return " ".join(map(_told, read))

    async def scenario(stack: dict[str, Any]) -> None:
        runtime = Runtime(stack)
        await _prepare(runtime, stack["signer_key"])
        async with runtime.as_principal(AGENT, "federation:admin") as client:
            await attach(client, TENANT_GRAPH, tmp_path)
        listed = await _read(runtime, "ListForeignSources", {})
        assert {"service-map", "owner-register"} <= set(_told(listed).split('"'))
        told = await ask(runtime)
        for value in (*first.services, *first.owners):
            assert value in told
        assert "newsletter" not in told
        fill(tmp_path, second)  # nothing was copied, so the next answer is the new one
        told = await ask(runtime)
        assert second.services[0] in told and first.services[0] not in told

    with _engine_process({ENGINE_ROOTS: str(tmp_path)}) as stack:
        asyncio.run(scenario(stack))
