"""A source sync asks a real engine for the accepted pack before it reads (ARBORA-OPS-R020.6.2).

The engine, the pack status, the work item and the checkpoint are real; only the
connector's gateway is a double, because it must show that nobody called it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from tests.fleet.test_run_pause_real_engine import _engine, _engine_process
from tests.ingest.test_connector_sources import DECLARATION, _Fleet
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT, TENANT_GRAPH

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-OPS-R020.6.2"),
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]


def test_a_connector_without_an_accepted_pack_reads_nothing() -> None:
    from arbora.ingest.connector_sources import ConnectorIngestRunner
    from arbora.mcp_server.served_engine import SessionRoutedClient
    from arbora.security.session import use_session
    from arbora.semantic_provisioning import CONTROL_GRAPH, ensure_base_graphs
    from tests.a2a.test_tool_task_native import _session

    async def exercise(stack: dict[str, Any]) -> None:
        engine, pool = _engine(stack)
        session: Any = _session().with_graph(TENANT_GRAPH)
        fleet = _Fleet()
        runner = ConnectorIngestRunner(
            fleet=fleet,
            data=SessionRoutedClient(pool, TENANT_GRAPH),
            control=SessionRoutedClient(pool, CONTROL_GRAPH),
        )
        caller = SimpleNamespace(tenant=TENANT, session=session)
        with use_session(session):
            await ensure_base_graphs(engine=engine, session=session)
            receipt = await runner.sync_source(
                tenant=TENANT,
                source_id="fixture/items",
                mode="full",
                idempotency_key="no-accepted-pack",
                caller=caller,
            )
            status = await runner.get_source_status(
                tenant=TENANT, source_id="fixture/items", caller=caller
            )
        await pool.close()
        assert (receipt.status, receipt.reason) == ("failed", "contract_not_accepted")
        assert str(DECLARATION["connector"]) in str(receipt.detail)
        assert fleet.calls == []
        assert status.sync_reason == "contract_not_accepted"
        assert status.last_job_id == receipt.job_id

    with _engine_process() as stack:
        asyncio.run(exercise(stack))
