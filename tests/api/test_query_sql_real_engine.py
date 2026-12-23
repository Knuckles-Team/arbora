"""``query.sql`` over HTTP and MCP against the real engine (ARBORA-OPS-R018.2)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import msgpack
import pytest

from arbora.api.ops import engine_calls, query_engine
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
)
from tests.fleet.test_run_pause_real_engine import _engine_process
from tests.test_real_boot import (
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    _mcp_session,
    _post_op,
    _structured,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(600),
    pytest.mark.spec("ARBORA-OPS-R018.2"),
]

QUERY = "SELECT 1 AS n, 'a_b%' AS name, 9007199254740993 AS big"
EXPECTED = {
    "columns": ["n", "name", "big"],
    "rows": [[1, "a_b%", "9007199254740993"]],
    "warnings": [],
}


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _booted_stack(extra_token_roles=("query:sql",)) as booted:
        yield booted


def test_http_answers_readable_rows(stack: dict[str, Any]) -> None:
    assert _post_op(stack, "query.sql", {"query": QUERY})["result"] == EXPECTED


async def test_mcp_answers_readable_rows(stack: dict[str, Any]) -> None:
    async with await _mcp_session(stack) as client:
        asked = _structured(
            await client.call_tool(
                "ask", {"op": "query.sql", "params": {"query": QUERY}}
            )
        )
    assert asked["ok"] is True, asked
    assert asked["result"] == EXPECTED


CHANGES = (
    "INSERT INTO nodes (id, name) VALUES ('sql-guard', 'x')",
    "UPDATE nodes SET name = 'x'",
    "DELETE FROM nodes",
    "CREATE TABLE sql_guard (a INT)",
    "DROP TABLE sql_guard",
    "-- a read\nDELETE FROM nodes",
    "WITH a AS (SELECT 1) DELETE FROM nodes",
    "WITH a AS (DELETE FROM nodes RETURNING id) SELECT * FROM a",
    "/* a read */ UPDATE nodes SET name = 'x'",
    "SELECT 1; DELETE FROM nodes",
    "SELECT 1; SELECT 2; DROP TABLE nodes",
    "DECLARE c CURSOR FOR DELETE FROM nodes RETURNING id",
    "SELECT nextval('sql_guard')",
)
TABLES = "SELECT table_schema, table_name FROM information_schema.tables ORDER BY 1, 2"


def _ask(stack: dict[str, Any], text: str) -> dict[str, Any]:
    return _post_op(stack, "query.sql", {"query": text})["result"]


def _refusal(stack: dict[str, Any], params: dict[str, Any]) -> Any:
    return httpx.post(
        f"{stack['base_url']}/api/v1/ops/query.sql",
        json=params,
        headers={"Authorization": f"Bearer {stack['token']}"},
        timeout=30,
    ).json()


async def test_no_change_passes_over_http_or_mcp(stack: dict[str, Any]) -> None:
    ids = [row[0] for row in _ask(stack, "SELECT id FROM nodes LIMIT 5")["rows"]]
    named = ", ".join("'" + node.replace("'", "''") + "'" for node in ids)
    content = f"SELECT * FROM nodes WHERE id IN ({named}) ORDER BY id"
    before = [_ask(stack, text) for text in (content, TABLES)]
    assert len(before[0]["rows"]) == len(ids) > 0 and before[1]["rows"]
    async with await _mcp_session(stack) as client:
        for text in CHANGES:
            params = {"query": text}
            answers = (
                _refusal(stack, params),
                _structured(
                    await client.call_tool("ask", {"op": "query.sql", "params": params})
                ),
            )
            for answer in answers:
                assert answer["ok"] is False, (text, answer)
                assert answer["error"]["code"] == "INVALID_ARGUMENT", (text, answer)
    assert [_ask(stack, text) for text in (content, TABLES)] == before


async def _served(runtime: Runtime, who: str, text: str) -> dict[str, Any]:
    """``query.sql`` for one person who may also write."""
    scopes = ("query:sql", "kg:read", "kg:write", "node:write")
    op = next(op for op in query_engine.operations() if op.id == "query.sql")
    async with runtime.as_principal(who, *scopes) as client:
        caller = SimpleNamespace(
            principal=who,
            tenant=TENANT,
            engine_claims=runtime.claims(who, list(scopes)),
            effective_scopes=frozenset(scopes),
        )
        context = SimpleNamespace(
            caller=caller,
            client=client,
            service_identity=False,
            operation_services=SimpleNamespace(runtime=runtime),
            services={},
        )
        return await query_engine.handle_query_sql(context, {"query": text}, op)


BODIES = {
    "ins_row": "INSERT INTO guard_rows (a) VALUES (2)",
    "upd_row": "UPDATE guard_rows SET a = 3",
    "del_row": "DELETE FROM guard_rows",
    "upd_node": "UPDATE nodes SET name = 'x'",
    "del_node": "DELETE FROM nodes",
}


async def _stored_function_scenario(runtime: Runtime) -> None:
    """A changing word in the body of a stored function changes nothing either."""
    from medulla.generated import send_by_id

    setup = ["CREATE TABLE guard_rows (a INT)", "INSERT INTO guard_rows VALUES (1)"]
    for name, change in BODIES.items():
        body = f"BEGIN {change}; RETURN 1; END"
        setup.append(
            f"CREATE FUNCTION {name}() RETURNS int AS $$ {body} $$ LANGUAGE plpgsql"
        )
    async with runtime.as_principal(
        OWNER, "query:sql", "kg:read", "kg:write", "kg:admin"
    ) as client:
        for text in setup:
            await send_by_id(
                client,
                "Sql",
                {"query": text},
                TENANT_GRAPH,
                idempotency_key=uuid.uuid4().hex,
            )
    reads = ("SELECT a FROM guard_rows", "SELECT * FROM nodes ORDER BY id", TABLES)
    before = [await _served(runtime, OWNER, text) for text in reads]
    assert before[0]["rows"] == [[1]] and before[1]["rows"]
    for name in BODIES:
        # An answer or a refusal: only the state counts.
        call = _served(runtime, OWNER, f"SELECT {name}()")
        answers: list[Any] = await asyncio.gather(call, return_exceptions=True)
        answer = answers[0]
        print(name, repr(answer)[:200])
        after = [await _served(runtime, OWNER, text) for text in reads]
        assert after == before, (name, answer)


async def _own_rows_scenario(stack: dict[str, Any]) -> None:
    from medulla.generated import send_by_id

    runtime = Runtime(stack)
    await _prepare(runtime, stack["signer_key"])
    for who, node in ((OWNER, "note-owner"), (AGENT, "note-agent")):
        async with runtime.as_principal(who, "kg:write", "node:write") as client:
            body = {"type": "Note", "node_type": "Note", "name": "The 50% plan"}
            await send_by_id(
                client,
                "CreateNodeIfAbsent",
                {
                    "node_id": node,
                    "properties_msgpack": msgpack.packb(
                        {**body, "_owner_id": who, "_shared_scope": "private"}
                    ),
                },
                TENANT_GRAPH,
                idempotency_key=uuid.uuid4().hex,
            )
    text = (
        "SELECT id FROM nodes WHERE lower(name) LIKE lower('%50\\% PLAN%') ESCAPE '\\'"
    )
    for who, node in ((OWNER, "note-owner"), (AGENT, "note-agent")):
        found = await _served(runtime, who, text)
        assert found["rows"] == [[node]], (who, found)
    await _stored_function_scenario(runtime)


def test_a_person_finds_no_matching_row_of_somebody_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def graph(_context: Any) -> str:
        return TENANT_GRAPH

    monkeypatch.setattr(engine_calls, "caller_dispatch_graph", graph)
    with _engine_process() as stack:
        asyncio.run(_own_rows_scenario(stack))
