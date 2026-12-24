"""Nobody speaks with the authority of another on a shared engine client (R047.7)."""

from __future__ import annotations

import ast
import asyncio
import inspect
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import msgpack
import pytest
from medulla.client import MedullaClient

import arbora
from arbora.bound_client import (
    BoundClaimsClient,
    UnboundClaimsError,
    requiring_claims,
)
from arbora.epistemic import ClientContext, ConnectClient, EpistemicClientPool
from arbora.mcp_server.served_invocation import PoolRuns

pytestmark = pytest.mark.spec("ARBORA-HOST-R047.7")
ROOT = Path(arbora.__file__).parent


def person(name: str) -> ClientContext:
    return ClientContext(
        principal=f"usr:{name}",
        tenant="tenant:a",
        audience="medulla",
        agent_id=f"usr:{name}",
        roles=(),
        scopes=("graph:read",),
        policy_version="p1",
    )


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> EpistemicClientPool:
    """A pool over the real client; only the wire is replaced, and it answers the sender."""

    async def connect(cls: Any, **asked: Any) -> Any:
        return cls(
            None,
            None,
            "a-secret-for-this-test-only-32-bytes",
            asked["graph_name"],
            verified_context=asked["verified_context"],
        )

    async def answer(_self: Any, payload: bytes, **_more: Any) -> Any:
        request = msgpack.unpackb(payload)
        await asyncio.sleep(0)  # the others go on in between
        return {"id": request["id"], "result": request["agent_id"]}

    # The pool looks at which function connects, so the fake stands in the class itself.
    monkeypatch.setattr(MedullaClient, "connect", classmethod(connect))
    monkeypatch.setattr(MedullaClient, "_roundtrip", answer)
    return EpistemicClientPool(cast(ConnectClient, MedullaClient.connect))


async def asks(client: Any) -> Any:
    answer = await client._send("GetNodeProperties", {"node_id": "n"}, "graph")
    return getattr(answer, "payload", answer)


async def test_a_shared_client_speaks_for_nobody_until_it_is_told(
    pool: EpistemicClientPool,
) -> None:
    client: Any = await pool.connected_client(person("anna"), "graph")
    with pytest.raises(UnboundClaimsError):
        await asks(client)
    same: Any = await pool.connected_client(person("ben"), "graph")
    assert same is client
    with pytest.raises(UnboundClaimsError):  # and never as Anna, who connected first
        await asks(same)
    async with pool.bind(person("ben"), "graph") as bound:
        assert "usr:ben" in str(await asks(bound))
    with pytest.raises(UnboundClaimsError):
        await asks(client)


async def test_twenty_people_at_once_are_each_answered_as_themselves(
    pool: EpistemicClientPool,
) -> None:
    names = [f"p{number}" for number in range(20)]

    async def three(name: str) -> list[str]:
        async with pool.bind(person(name), "graph") as client:
            return [str(await asks(client)) for _ in range(3)]

    answers = await asyncio.gather(*map(three, names))
    assert pool.graph_count == 1
    for name, heard in zip(names, answers, strict=True):
        assert len(heard) == 3 and all(f"usr:{name}'" in f"{said}'" for said in heard)


async def test_the_record_of_a_run_is_read_as_the_process_inside_a_persons_call(
    pool: EpistemicClientPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    async def get(self: Any, **_which: Any) -> str:
        asked.append(self._client._effective_verified_context()["principal"])
        return "run"

    client: Any = await pool.connected_client(person("anna"), "__control__")
    monkeypatch.setattr(type(client.work_items), "get", get)
    monkeypatch.setattr("arbora.semantic_provisioning.CONTROL_GRAPH", "__control__")
    runs = PoolRuns(pool, lambda _tenant: person("process"))
    with client.use_verified_context(person("ben").to_claims()):
        assert await runs.get(tenant="tenant:a", work_item_id="w") == "run"
    assert asked == ["usr:process"]


def test_the_engine_client_reads_the_claims_of_the_connection_only_where_it_is_sealed() -> (
    None
):
    """A new reader of the first connection's claims in the client would be a way round."""
    tree = ast.parse(inspect.getsource(MedullaClient))
    readers = {
        method.name
        for method in ast.walk(tree)
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        for node in ast.walk(method)
        if isinstance(node, ast.Attribute)
        and node.attr == "_verified_context"
        and isinstance(node.ctx, ast.Load)
    }
    sealed = {"_effective_verified_context", "_capture_verified_binding"}
    assert readers == sealed
    assert sealed <= set(vars(BoundClaimsClient))


#: Who may take the shared client without claims, because it binds them for each request.
BINDERS = {
    "api/invoke/bootstrap.py": {"_client"},
    "mcp_server/browser_state.py": {"_call_async"},
    "mcp_server/served_engine.py": {"_bound", "connected"},
    "mcp_server/served_invocation.py": {
        "_process_cutoffs",
        "audit_client",
        "process_client",
        "broker_startup",
        "service_client",
        "control_client",
    },
}


def _takers(source: str) -> set[str]:
    """The innermost functions that call ``connected_client``."""
    found: set[str] = set()

    def visit(node: ast.AST, inside: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            inside = node.name
        if isinstance(node, ast.Attribute) and node.attr == "connected_client":
            found.add(inside)
        for child in ast.iter_child_nodes(node):
            visit(child, inside)

    visit(ast.parse(source), "")
    return found


def test_only_the_named_places_take_a_client_without_claims() -> None:
    takers = {
        str(path.relative_to(ROOT)): found
        for path in ROOT.rglob("*.py")
        if (found := _takers(path.read_text(encoding="utf-8")))
    }
    assert takers == BINDERS


async def test_another_way_to_connect_brings_no_client_that_speaks_for_somebody(
    pool: EpistemicClientPool,
) -> None:
    async def wrapped(**asked: Any) -> Any:
        return await MedullaClient.connect(**asked)

    async def bound(**asked: Any) -> Any:
        return await BoundClaimsClient.connect(**asked)

    graph = {"graph_name": "g", "verified_context": person("anna").to_claims()}
    with pytest.raises(UnboundClaimsError):
        await requiring_claims(wrapped)(**graph)
    assert isinstance(await requiring_claims(bound)(**graph), BoundClaimsClient)


def test_a_forgotten_binding_is_a_fault_and_no_missing_right() -> None:
    assert not issubclass(UnboundClaimsError, PermissionError)


#: What a generator may hold while it hands out its parts: nothing that binds a caller.
HELD_BY_GENERATORS = {"aclosing", "fdopen", "scanner", "stream"}


def _own_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """The nodes of a function without those of the functions inside it."""
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            yield child
            yield from _own_nodes(child)


def _name(node: ast.expr) -> str:
    while isinstance(node, ast.Call):
        node = node.func
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "?")


def _is_generator(node: ast.AST) -> bool:
    """A function that hands out parts; a context manager is none."""
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    marks = {_name(mark) for mark in node.decorator_list}
    return not {"contextmanager", "asynccontextmanager"} & marks


def _yields(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Yield | ast.YieldFrom) for n in _own_nodes(node))


def _held_across_a_yield(source: str) -> set[str]:
    """What stays open while a generator waits for whoever reads it."""
    functions = filter(_is_generator, ast.walk(ast.parse(source)))
    nodes = [node for function in functions for node in _own_nodes(function)]
    blocks = [n for n in nodes if isinstance(n, ast.With | ast.AsyncWith)]
    items = [item for block in blocks if _yields(block) for item in block.items]
    return {_name(item.context_expr) for item in items}


def test_no_generator_hands_out_a_part_inside_a_binding() -> None:
    """The reader of the part would go on with the claims that are bound there."""
    held = {
        name
        for path in ROOT.rglob("*.py")
        for name in _held_across_a_yield(path.read_text(encoding="utf-8"))
    }
    assert held == HELD_BY_GENERATORS
    leaking = "async def f():\n  with client.use_verified_context(c):\n    yield 1\n"
    assert _held_across_a_yield(leaking) == {"use_verified_context"}
