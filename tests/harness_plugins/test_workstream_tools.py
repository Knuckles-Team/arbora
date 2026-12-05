"""A session's tool set persists across sessions and connectors (ARBORA-HARNESS-PLUGINS-R017)."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import workstreams as ws
from tests.api.test_workstreams import ATTACH, OP, Graph


def digest(char: str) -> str:
    return "sha256:" + char * 64


def tool(server: str, name: str, char: str = "a") -> dict[str, str]:
    return {"server": server, "tool": name, "schema_digest": digest(char)}


class Loader:
    """The door's loader: the current digest of each tool, or why it cannot load."""

    def __init__(self, current: Mapping[tuple[str, str], Any]) -> None:
        self.current = dict(current)

    def note_attached(self, _caller: Any, _session: str) -> None:
        return None

    def forget(self, _caller: Any, _session: str) -> None:
        return None

    async def resolve(self, _context: Any, server: str, name: str) -> Any:
        return self.current.get((server, name))


def principal(name: str, loader: Loader | None = None) -> Any:
    services = {"workstream_tool_loader": loader} if loader else {}
    return SimpleNamespace(
        caller=SimpleNamespace(principal=name, tenant="tenant:a"), services=services
    )


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> Graph:
    graph = Graph()
    monkeypatch.setattr(ws, "engine_send", graph.send)
    return graph


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R017.1")
async def test_loaded_tools_are_recorded_bounded_and_deduplicated(graph: Graph) -> None:
    alice = principal("alice")
    # A session with no workstream records nothing.
    none = await ws.handle_record_tools(
        alice, {"harness_session_id": "s1", "tools": [tool("a", "t")]}, OP
    )
    assert none["value"] == {"status": "no_workstream", "recorded": 0}
    await ws.handle_attach(alice, ATTACH, OP)
    clock = iter(range(100, 10_000))
    await ws.handle_record_tools(
        alice,
        {"harness_session_id": "s1", "tools": [tool("a", "one"), tool("b", "two")]},
        OP,
        clock_ms=lambda: next(clock),
    )
    again = await ws.handle_record_tools(
        alice,
        {"harness_session_id": "s1", "tools": [tool("a", "one", "c")]},
        OP,
        clock_ms=lambda: next(clock),
    )
    assert again["value"]["recorded"] == 2
    key = ws.workstream_key("tenant:a", "alice", ATTACH["workspace_root"])
    held = graph.nodes[key]["tool_set"]
    # One entry per (server, tool), the repeat is the most recent with its new digest.
    assert [(t["server"], t["tool"]) for t in held] == [("b", "two"), ("a", "one")]
    assert held[1]["schema_digest"] == digest("c")
    # The set is bounded at 256 entries and keeps the most recent.
    many = [tool("s", f"t{i}") for i in range(64)]
    for _ in range(5):
        await ws.handle_record_tools(
            alice, {"harness_session_id": "s1", "tools": many}, OP
        )
    for batch in range(5):
        await ws.handle_record_tools(
            alice,
            {
                "harness_session_id": "s1",
                "tools": [tool("n", f"x{batch}-{i}") for i in range(64)],
            },
            OP,
        )
    held = graph.nodes[key]["tool_set"]
    assert len(held) == ws.MAX_TOOLS == 256
    assert held[-1]["tool"] == "x4-63"
    # Another principal's session never writes this workstream.
    foreign = await ws.handle_record_tools(
        principal("bob"), {"harness_session_id": "s1", "tools": [tool("a", "t")]}, OP
    )
    assert foreign["value"]["status"] == "no_workstream"


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R017.2")
async def test_attach_preloads_current_tools_and_drops_gone_or_denied_ones(
    graph: Graph,
) -> None:
    plain = principal("alice")
    await ws.handle_attach(plain, ATTACH, OP)
    await ws.handle_record_tools(
        plain,
        {
            "harness_session_id": "s1",
            "tools": [
                tool("a", "kept"),
                tool("a", "changed"),
                tool("b", "gone"),
                tool("c", "denied"),
            ],
        },
        OP,
    )
    loader = Loader(
        {
            ("a", "kept"): {"status": "ok", "schema_digest": digest("a")},
            ("a", "changed"): {"status": "ok", "schema_digest": digest("f")},
            ("c", "denied"): {"status": "denied"},
        }
    )
    second = {**ATTACH, "harness": "opencode", "harness_session_id": "s2"}
    answer = (await ws.handle_attach(principal("alice", loader), second, OP))["value"]
    assert {t["tool"]: t["schema_digest"] for t in answer["tools"]} == {
        "kept": digest("a"),
        "changed": digest("f"),
    }
    assert answer["dropped"] == [
        {"server": "b", "tool": "gone", "reason": "gone"},
        {"server": "c", "tool": "denied", "reason": "denied"},
    ]
    # Re-attaching an attached session answers the same restored set.
    repeat = (await ws.handle_attach(principal("alice", loader), second, OP))["value"]
    assert repeat["status"] == "already_attached" and repeat["tools"] == answer["tools"]


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R017.3")
async def test_tools_survive_a_switch_from_claude_code_to_opencode(
    graph: Graph,
) -> None:
    loader = Loader(
        {
            ("search", "web"): {"status": "ok", "schema_digest": digest("1")},
            ("tickets", "open"): {"status": "ok", "schema_digest": digest("2")},
        }
    )
    alice = principal("alice", loader)
    await ws.handle_attach(alice, ATTACH, OP)
    await ws.handle_record_tools(
        alice,
        {
            "harness_session_id": "s1",
            "tools": [tool("search", "web", "1"), tool("tickets", "open", "2")],
        },
        OP,
    )
    switched = (
        await ws.handle_attach(
            alice, {**ATTACH, "harness": "opencode", "harness_session_id": "oc-1"}, OP
        )
    )["value"]
    assert {(t["server"], t["tool"]) for t in switched["tools"]} == {
        ("search", "web"),
        ("tickets", "open"),
    }
    assert switched["dropped"] == []


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R017.1")
async def test_a_multiplexer_load_hands_its_tools_to_the_recorder() -> None:
    from arbora.fleet.catalog_items import CatalogItem, FleetCatalog
    from arbora.fleet.multiplexer_ops import MultiplexerOps
    from arbora.fleet.session_loads import SessionLoads
    from tests.fleet._pin_harness import caller_for

    rows = (
        CatalogItem("fleet:tool:s/read", "tool", "read", server="s", schema={"a": 1}),
        CatalogItem("fleet:prompt:s/p", "prompt", "p", server="s"),
    )
    seen: list[list[dict[str, str]]] = []

    async def source() -> tuple[CatalogItem, ...]:
        return rows

    async def allow(_item: Any, _caller: Any) -> bool:
        return True

    async def nothing(*_a: Any, **_k: Any) -> Any:
        return None

    async def notified(_key: str) -> bool:
        return True

    async def recorder(_caller: Any, tools: list[dict[str, str]]) -> None:
        seen.append(tools)

    ops = MultiplexerOps(
        catalog=FleetCatalog([source], allow),
        sessions=SessionLoads(),
        loadable=allow,
        callable_item=allow,
        mount=nothing,
        notify=notified,
        invoke=nothing,
        health=lambda: {},
        session_key_for=lambda c: f"{c.tenant}:{c.principal}",
        coverage_registry=lambda: (),
        coverage_endpoints=lambda: (),
        unadmitted_servers=lambda: [],
        tool_recorder=recorder,
    )
    who = caller_for(("mcp:delegate", "mcp:discover"))
    await ops.load_tools(who, "tenant:alice", ["fleet:tool:s/read", "fleet:prompt:s/p"])
    # Only the tool is handed over, with a sha256 digest of its schema.
    assert [(t["server"], t["tool"]) for t in seen[0]] == [("s", "read")]
    assert seen[0][0]["schema_digest"].startswith("sha256:")


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R017.3")
async def test_a_served_session_records_a_tool_and_a_later_attach_restores_it(
    graph: Graph,
) -> None:
    """The real invoke pipeline, multiplexer and holder: attach, call a tool, attach again."""
    from dataclasses import replace

    from arbora.api.invoke import invoke
    from arbora.api.ops.fleet import operations as fleet_operations
    from arbora.api.registry import Registry, Surface
    from arbora.fleet.workstream_tools import WorkstreamTools
    from arbora.mcp_server.fleet_composition import session_key
    from tests.fleet._pin_harness import caller_for, harness

    state = await harness()
    holder = WorkstreamTools()
    holder.bind(state.ops, _bound_invoke(state), session_key)
    state.ops._tool_recorder = holder.record
    registry = Registry([*fleet_operations(), *ws.operations()])

    async def dispatch(op: Any, params: Any, context: Any) -> Any:
        handler = getattr(ws, op.binding.handler.rpartition(".")[2])
        return await handler(context, params, op)

    runtime = state.services.runtime
    runtime.bindings = {**runtime.bindings, "workstream_tool_loader": holder}
    runtime.dispatch = dispatch
    services = replace(state.services, registry=registry)
    state.services_ws = services
    alice = caller_for(
        ("mcp:discover", "mcp:delegate", "data:read", "workstream:write")
    )

    async def write(op: str, params: dict[str, Any], key: str) -> Any:
        result = await invoke(
            op, params, alice, Surface.MCP, services=services, idempotency_key=key
        )
        assert result.code == "OK", result
        return result.value

    first = await write("workstream.attach", ATTACH, "k-1")
    assert first["value"]["tools"] == []
    # Calling a tool through the gateway records it on the attached workstream.
    await state.ops.admitted_tool(alice, "s", "read")
    held = next(n for n in graph.nodes.values() if n.get("tool_set"))["tool_set"]
    assert [(t["server"], t["tool"]) for t in held] == [("s", "read")]
    # A later session of the same workstream, in another harness, restores it.
    second = await write(
        "workstream.attach",
        {**ATTACH, "harness": "opencode", "harness_session_id": "oc-9"},
        "k-2",
    )
    assert [(t["server"], t["tool"]) for t in second["value"]["tools"]] == [
        ("s", "read")
    ]
    assert second["value"]["dropped"] == []
    assert "fleet:tool:s/read" in state.ops.sessions.loaded(session_key(alice))


def _bound_invoke(state: Any) -> Any:
    async def bound(op: str, params: Any, caller: Any, surface: Any, **kw: Any) -> Any:
        from arbora.api.invoke import invoke

        return await invoke(
            op, params, caller, surface, services=state.services_ws, **kw
        )

    return bound
