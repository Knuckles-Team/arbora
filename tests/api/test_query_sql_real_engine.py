"""``query.sql`` over HTTP and MCP against the real engine (ARBORA-OPS-R018.2)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.test_real_boot import _booted_stack, _mcp_session, _post_op, _structured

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
