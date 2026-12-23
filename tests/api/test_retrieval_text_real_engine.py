"""The text search against a real engine: its index, its words and its rights."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.ops import engine_calls
from arbora.api.ops.registry_factory import get_registry
from arbora.api.ops.retrieval import handle_retrieval_search
from arbora.api.ops.retrieval_space import EngineRetriever
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
)

MARKING = "text-search-secret"
READ = ("kg:read",)
WRITE = ("kg:read", "kg:write", f"marking:{MARKING}")
ROWS: dict[str, dict[str, object]] = {
    "doc:tower": {
        "type": "Document",
        "title": "Opening Hours",
        "text": "The Lighthouse opens at nine. 灯塔 九点 开门.",
    },
    "note:tower": {"type": "Note", "body": "Der Leuchtturm schließt um fünf."},
    "page:plain": {"type": "Page", "title": "Harbour map"},
}
#: A person's own row that claims to be a piece of a shared document.
FORGED = {
    "type": "KnowledgeAtom",
    "chunk": {"ordinal": 0},
    "piece_of": "doc:shared",
    "text": "Ferry ferry ferry.",
}
SHARED: dict[str, dict[str, object]] = {
    "doc:shared": {"type": "Document", "text": "Ferry departures at noon."},
    "doc:marked": {
        "type": "Document",
        "text": "Hidden vault below pier seven.",
        "_markings": [MARKING],
    },
}


async def _add(client: Any, node_id: str, row: dict[str, Any], scope: str) -> None:
    from medulla.generated import send_by_id

    blob = msgpack.packb({**row, "_shared_scope": scope})
    params = {"node_id": node_id, "properties_msgpack": blob}
    key = uuid.uuid4().hex
    await send_by_id(client, "AddNode", params, TENANT_GRAPH, idempotency_key=key)


async def _write(runtime: Runtime) -> None:
    async with runtime.as_principal(PROCESS_SUBJECT, "kg:admin", "kg:write") as client:
        await _add(client, f"marking:{MARKING}", {"type": "Marking"}, "org")
    async with runtime.as_principal(OWNER, *WRITE) as client:
        for node_id, row in ROWS.items():
            await _add(client, node_id, row, "private")
        for node_id, row in SHARED.items():
            await _add(client, node_id, row, "org")


async def _found(
    runtime: Runtime, who: str, query: str, scopes: tuple[str, ...] = READ
) -> list[str]:
    async with runtime.as_principal(who, *scopes) as client:
        context = SimpleNamespace(
            caller=SimpleNamespace(
                tenant=TENANT, engine_claims=runtime.claims(who, scopes)
            ),
            client=client,
            idempotency_key=None,
            services={"retriever": EngineRetriever()},
        )
        answer = await handle_retrieval_search(
            context,
            {"query": query, "context_budget": 4096},
            get_registry()["retrieval.search"],
        )
    return [hit["ref"].split("@")[0] for hit in answer["value"]["hits"]]


async def _journey(stack: dict[str, Any]) -> None:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    await _write(runtime)
    finds = {
        "Lighthouse": ["doc:tower"],
        "when does the lighthouse open": ["doc:tower"],
        "Opening Hours": ["doc:tower"],
        "SCHLIESST leuchtturm": ["note:tower"],
        "schließt": ["note:tower"],
        "灯塔": ["doc:tower"],
        "harbour": ["page:plain"],
        "it's (a:lighthouse) AND": ["doc:tower"],
        "nowhere": [],
    }
    owner = {query: await _found(runtime, OWNER, query) for query in finds}
    assert owner == finds
    stranger = {query: await _found(runtime, AGENT, query) for query in finds}
    assert stranger == dict.fromkeys(finds, [])
    assert await _found(runtime, AGENT, "FERRY") == ["doc:shared"]


async def _marked_journey(stack: dict[str, Any]) -> None:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    await _write(runtime)
    for person in (OWNER, AGENT):
        assert await _found(runtime, person, "vault") == []
    holder = await _found(runtime, AGENT, "VAULT", (*READ, f"marking:{MARKING}"))
    assert holder == ["doc:marked"]


async def _forged_journey(stack: dict[str, Any]) -> None:
    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    await _write(runtime)
    async with runtime.as_principal(AGENT, "kg:read", "kg:write") as client:
        await _add(client, "note:forged", FORGED, "org")
    ferry = await _found(runtime, OWNER, "FERRY")
    assert sorted(ferry) == ["doc:shared", "note:forged"]


@pytest.mark.real_boot
@pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S)
@pytest.mark.spec("ARBORA-OPS-R021.2.3")
@pytest.mark.parametrize("journey", [_journey, _marked_journey, _forged_journey])
def test_a_person_finds_only_what_they_may_read(
    monkeypatch: pytest.MonkeyPatch, journey: Any
) -> None:
    async def graph(_context: Any) -> str:
        return TENANT_GRAPH

    monkeypatch.setattr(engine_calls, "caller_dispatch_graph", graph)
    with _engine_process() as stack:
        asyncio.run(journey(stack))
