"""The agent and workflow catalog against a real engine: its query and its rights."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import msgpack
import pytest

from arbora.api.contracts.catalog import CatalogReadAuthority
from arbora.mcp_server.served_engine import ServedEngine
from arbora.unique_records import record_body
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    TENANT_GRAPH,
    Runtime,
    _prepare,
)
from tests.api.contracts.test_catalog import _session
from tests.api.test_retrieval_text_real_engine import READ, WRITE, _add
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

PROMPTS = {"private": "Mine alone.", "org": "For everybody."}


class _Answered(ServedEngine):
    """The served engine over rows that the real engine gave to one person."""

    def __init__(self, rows: dict[str, list[Any]]) -> None:
        super().__init__(None)
        self._rows = rows

    def _session_client(self) -> Any:
        return None

    def _cypher_rows(self, client: Any, query: str, params: Any) -> list[Any]:  # type: ignore[override]
        return self._rows[query]


async def _catalog(runtime: Runtime, who: str) -> tuple[Any, Any]:
    from arbora.api.contracts import catalog
    from arbora.security.session import use_session

    asked = (catalog._AGENT_CATALOG_QUERY, catalog._WORKFLOW_CATALOG_QUERY)
    async with runtime.as_principal(who, *READ) as client:
        rows = {query: list(await client.query.cypher_read(query)) for query in asked}
    authority = CatalogReadAuthority(_Answered(rows))
    with use_session(_session()):
        return (
            await authority.list_authorized_agents(),
            await authority.list_current_workflows(),
        )


async def _uses(client: Any, agent: str, tool: str) -> None:
    from medulla.generated import send_by_id

    blob = msgpack.packb({"relationship": "usesTool"})
    params = {"source_id": agent, "target_id": tool, "properties_msgpack": blob}
    key = uuid.uuid4().hex
    await send_by_id(client, "AddEdge", params, TENANT_GRAPH, idempotency_key=key)


async def _journey(stack: dict[str, Any]) -> dict[str, set[str]]:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    async with runtime.as_principal(OWNER, *WRITE) as client:
        for scope, prompt in PROMPTS.items():
            row = record_body("Agent", {"name": scope, "system_prompt": prompt})
            await _add(client, f"agent:{scope}", row, scope)
            tool = record_body("Tool", {"name": f"{scope} tool"})
            await _add(client, f"tool:{scope}", tool, scope)
            await _uses(client, f"agent:{scope}", f"tool:{scope}")
            flow = {"name": scope, "status": "active", "revision": 1}
            flow["content_hash"] = "a" * 64
            body = record_body("WorkflowDefinition", flow)
            await _add(client, f"workflow:{scope}", body, scope)
    seen: dict[str, set[str]] = {}
    for who in (OWNER, AGENT):
        agents, workflows = await _catalog(runtime, who)
        assert {agent.name for agent in agents} == {flow.name for flow in workflows}
        seen[who] = {str(agent.system_prompt) for agent in agents}
        assert {agent.tools for agent in agents} == {
            (f"{agent.name} tool",) for agent in agents
        }
    return seen


@pytest.mark.real_boot
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
@pytest.mark.spec("ARBORA-HOST-R018")
def test_a_prompt_that_belongs_to_somebody_else_does_not_show() -> None:
    with _engine_process() as stack:
        seen = asyncio.run(_journey(stack))
    assert seen == {OWNER: set(PROMPTS.values()), AGENT: {PROMPTS["org"]}}
