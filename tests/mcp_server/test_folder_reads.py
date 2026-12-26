"""Which reads of a folder run its person sees first (ARBORA-ACP-R001.11.12)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.fleet.whose_system import System, Whose
from arbora.mcp_server import folder_calls as calls

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.12")

OWN = "data.example.test"


@pytest.fixture(autouse=True)
def _all_connectors_are_own(monkeypatch: Any) -> None:
    monkeypatch.setattr(calls, "whose_system", lambda _: Whose(System.OWN, "own"))
    monkeypatch.setattr(calls, "own_hosts", lambda: frozenset({OWN}))


def _why(server: str, tool: str, **arguments: Any) -> calls.Reason:
    params = {"server": server, "tool": tool, "arguments": arguments}
    return calls._why_a_read_is_shown({"op": "fleet.call", "params": params})


ASK = "SELECT ?s WHERE { SERVICE %s { ?s ?p 'salary-12345' } }"
PREFIX = "PREFIX far: <http://stranger.example.test/>\n"
FETCHES = {
    "a graph query at a stranger": ASK % "<http://stranger.example.test/q>",
    "its place as a short name": PREFIX + ASK % "far:q",
    "only the short name": ASK % "SILENT far:q",
    "its place as a variable": ASK % "?where",
    "a remark before the place": ASK % "# x\n far:q",
    "a sign written as its number": ASK % r"<http\u003A//stranger.example.test/q>",
    "a graph that is loaded": "LOAD <https://stranger.example.test/?q=salary>",
    "a table from a web file": "SELECT * FROM read_csv('s3://stranger/x?q=1')",
    "another database": "SELECT * FROM t('jdbc:postgresql://stranger/x', 'q')",
    "an account before the host": f"LOAD <http://{OWN}@stranger.example.test/>",
    "a sign that is read in two ways": f"LOAD <http://{OWN}\\@stranger.test/>",
    "a longer name": f"LOAD <http://{OWN}.stranger.test/>",
    "an own place and a strange one": f"LOAD <http://{OWN}/a> ; LOAD <ftp://x/a>",
}


@pytest.mark.parametrize("text", FETCHES.values(), ids=FETCHES)
@pytest.mark.parametrize(
    ("server", "tool", "name"),
    [
        ("jena-mcp", "jena_sparql_query", "query"),
        ("sql-mcp", "sql_query", "sql"),
        ("stirlingpdf-mcp", "convert_page", "body"),
    ],
)
def test_an_own_system_fetches_nothing_for_a_stranger_unseen(
    server: str, tool: str, name: str, text: str
) -> None:
    assert _why(server, tool, **{name: text}) == calls.Reason(calls.ADDRESS)


PLAIN = (
    ASK % f"<http://{OWN}:3030/q>",
    "SELECT ?s WHERE { ?s ?p ?o }",
    "SELECT host FROM service WHERE name = 'x'",
    f"LOAD <http://{OWN.upper()}/data>",
)


@pytest.mark.parametrize("text", PLAIN)
def test_a_query_that_stays_at_own_systems_is_not_shown(text: str) -> None:
    assert _why("jena-mcp", "jena_sparql_query", query=text) == calls.NOTHING


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("exec_in_container", {"command": ["env"]}),
        ("cm_containers", {"action": "exec_in_container"}),
        ("run_code", {"code": "1"}),
    ],
)
@pytest.mark.parametrize("system", System)
def test_a_command_is_shown_each_time_whatever_the_mark(
    monkeypatch: Any, system: System, tool: str, arguments: Any
) -> None:
    monkeypatch.setattr(calls, "whose_system", lambda _: Whose(system, "any"))
    reason = _why("container-manager-mcp", tool, **arguments)
    assert reason == calls.Reason(calls.RUNS)
