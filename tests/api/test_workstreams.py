"""Workstream operations over the engine record (ARBORA-HARNESS-PLUGINS-R004)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest
from medulla.client import _canonical_method_body

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import workstreams as ws
from arbora.api.registry import Confirm, Verb
from tests.harness_plugins.test_install_machine import described_edges


class Graph:
    """An in-memory engine: nodes, predecessors and the methods workstreams use."""

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[tuple[str, str]] = []
        self.sent: list[str] = []

    def _handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        """The methods the graph answers, keyed by engine method id."""
        return {
            "GetNodePropertiesBatch": self._node_batch,
            "CreateNodeIfAbsent": self._add_node,
            "AddEdge": self._add_edge,
            "CompareAndSetNodeFields": self._compare_and_set,
            "GetPredecessors": self._predecessors,
            "GetNodesByLabel": self._nodes_by_label,
            "CodeNavigation": self._code_navigation,
        }

    async def send(
        self, context: Any, method: str, params: dict[str, Any], **_: Any
    ) -> Any:
        self.sent.append(method)
        handler = self._handlers().get(method)
        if handler is None:
            raise AssertionError(method)
        return await handler(params)

    async def _node_batch(self, params: dict[str, Any]) -> Any:
        return [
            (i, msgpack.packb(self.nodes[i]))
            for i in params["node_ids"]
            if i in self.nodes
        ]

    async def _add_node(self, params: dict[str, Any]) -> None:
        self.nodes[params["node_id"]] = msgpack.unpackb(params["properties_msgpack"])

    async def _add_edge(self, params: dict[str, Any]) -> None:
        self.edges.append((params["source_id"], params["target_id"]))

    async def _compare_and_set(self, params: dict[str, Any]) -> None:
        node = self.nodes[params["node_id"]]
        for key, value in msgpack.unpackb(params["conditions_msgpack"]).items():
            assert node.get(key) == value
        node.update(msgpack.unpackb(params["updates_msgpack"]))

    async def _predecessors(self, params: dict[str, Any]) -> Any:
        return [s for s, t in self.edges if t == params["node_id"]]

    async def _nodes_by_label(self, params: dict[str, Any]) -> Any:
        return [
            (i, msgpack.packb(n))
            for i, n in sorted(self.nodes.items())
            if params["label"] in n.get("labels", ())
        ]

    async def _code_navigation(self, params: dict[str, Any]) -> Any:
        # An absent symbol answers no item and never a refusal; the served
        # tests route the method when the index holds a symbol.
        return {"items": []}


def caller(principal: str, tenant: str = "tenant:a") -> Any:
    return SimpleNamespace(caller=SimpleNamespace(principal=principal, tenant=tenant))


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> Graph:
    graph = Graph()
    monkeypatch.setattr(ws, "engine_send", graph.send)
    return graph


class Probe:
    """The code-graph probe the test controls: items, an error or a delay."""

    def __init__(self) -> None:
        #: What the probe answers; empty means no indexed symbol.
        self.items: list[dict[str, Any]] = []
        #: When set, the probe raises it instead of answering.
        self.error: Exception | None = None
        #: Seconds the probe sleeps before answering, for the timeout proof.
        self.delay: float = 0.0
        #: How many times the probe ran.
        self.sent = 0

    async def answer(self, params: dict[str, Any]) -> Any:
        self.sent += 1
        # The engine's own client reads the body, so a wrong shape fails here as there.
        _canonical_method_body("CodeNavigation", params)
        assert params == {"request": {"action": "nav", "limit": 1}}
        if self.error is not None:
            raise self.error
        if self.delay:
            await asyncio.sleep(self.delay)
        return {"items": list(self.items)}


@pytest.fixture
def probing(monkeypatch: pytest.MonkeyPatch) -> Probe:
    """The workstream graph plus a controlled code-graph probe."""
    graph = Graph()
    probe = Probe()

    async def send(context: Any, method: str, params: dict[str, Any], **_: Any) -> Any:
        if method == "CodeNavigation":
            return await probe.answer(params)
        return await graph.send(context, method, params)

    monkeypatch.setattr(ws, "engine_send", send)
    return probe


OP = ws.operations()[0]
ATTACH = {
    "harness": "claude-code",
    "harness_session_id": "s1",
    "workspace_root": "/w/repo",
}


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R004.1")
def test_key_holds_digest_and_never_the_path() -> None:
    key = ws.workstream_key("tenant:a", "alice", "/w/repo")
    assert "/w/repo" not in key and key.startswith("workstream:tenant:a:")
    assert key != ws.workstream_key("tenant:a", "bob", "/w/repo")
    assert key != ws.workstream_key("tenant:b", "alice", "/w/repo")


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R004.2")
async def test_attach_is_idempotent_and_bounded(graph: Graph) -> None:
    alice = caller("alice")
    first = (await ws.handle_attach(alice, ATTACH, OP, clock_ms=lambda: 5))["value"]
    assert first["status"] == "attached"
    key = first["workstream"]
    assert all("/w/repo" not in repr(node) for node in graph.nodes.values())
    again = (await ws.handle_attach(alice, ATTACH, OP, clock_ms=lambda: 6))["value"]
    assert again["status"] == "already_attached" and again["context"] == {}
    assert len(graph.edges) == 1
    other = await ws.handle_attach(
        alice, {**ATTACH, "harness": "opencode", "harness_session_id": "s2"}, OP
    )
    assert other["value"]["context"]["attached_sessions"] == [
        "client_session:tenant:a:s1"
    ]
    assert len(repr(other["value"]["context"]).encode()) <= ws.CONTEXT_BYTES
    assert key in graph.nodes


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R004.3")
async def test_checkpoint_records_the_handoff_for_the_next_harness(
    graph: Graph,
) -> None:
    alice = caller("alice")
    await ws.handle_attach(alice, ATTACH, OP)
    done = await ws.handle_checkpoint(
        alice,
        {
            "harness_session_id": "s1",
            "workspace_root": "/w/repo",
            "summary": "left off at step 3",
            "run_ids": ["r1"],
            "trigger": "stop",
        },
        OP,
        clock_ms=lambda: 9,
    )
    assert done["value"]["status"] == "checkpointed"
    joined = await ws.handle_attach(
        alice, {**ATTACH, "harness": "opencode", "harness_session_id": "s2"}, OP
    )
    context = joined["value"]["context"]
    assert context["last_checkpoint"] == "left off at step 3"
    assert context["open_run_ids"] == ["r1"]
    detached = caller("alice")
    await ws.handle_detach(detached, {"harness_session_id": "s1"}, OP)
    with pytest.raises(IllegalCheckpoint):
        await ws.handle_checkpoint(
            alice,
            {"harness_session_id": "s1", "workspace_root": "/w/repo", "summary": "x"},
            OP,
        )


IllegalCheckpoint = ws.IllegalAttachTransition


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R004.4")
async def test_cross_principal_read_matches_unknown(graph: Graph) -> None:
    await ws.handle_attach(caller("alice"), ATTACH, OP)
    unknown = {"workspace_root": "/w/never"}
    errors = []
    for who, params in (
        (caller("bob"), {"workspace_root": "/w/repo"}),
        (caller("alice", "tenant:b"), {"workspace_root": "/w/repo"}),
        (caller("alice"), unknown),
    ):
        with pytest.raises(OperationRefused) as err:
            await ws.handle_get(who, params, OP)
        errors.append((err.value.code, err.value.details))
    assert errors == [("WORKSTREAM_NOT_FOUND", {})] * 3
    with pytest.raises(OperationRefused):
        await ws.handle_detach(caller("bob"), {"harness_session_id": "s1"}, OP)
    mine = await ws.handle_list(caller("alice"), {}, OP)
    assert len(mine["value"]["workstreams"]) == 1
    assert (await ws.handle_list(caller("bob"), {}, OP))["value"]["workstreams"] == []
    assert (await ws.handle_detach(caller("alice"), {"harness_session_id": "s1"}, OP))[
        "value"
    ]["status"] == "detached"
    again = await ws.handle_detach(caller("alice"), {"harness_session_id": "s1"}, OP)
    assert again["value"]["status"] == "detached"


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R004.5")
def test_attachment_edges_match_the_ontology() -> None:
    assert described_edges("WorkstreamAttachmentTransition") == {
        (s.value, e.value, t.value) for (s, e), t in ws.ATTACH_EDGES.items()
    }
    with pytest.raises(ws.IllegalAttachTransition):
        ws.transition(ws.AttachmentState.DETACHED, ws.AttachmentEvent.CHECKPOINT)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R004.6")
def test_operations_and_scopes_are_registered() -> None:
    from arbora.api.ops.registry_factory import get_registry
    from arbora.security.scope_registry import scope_classes

    ops = {op.id: op for op in ws.operations()}
    assert set(ops) == {
        "workstream.attach",
        "workstream.checkpoint",
        "workstream.detach",
        "workstream.get",
        "workstream.list",
        "workstream.tools.record",
    }
    for op_id in (
        "workstream.attach",
        "workstream.checkpoint",
        "workstream.detach",
        "workstream.tools.record",
    ):
        assert ops[op_id].verb is Verb.WRITE
        assert ops[op_id].confirm is Confirm.NONE
        assert ops[op_id].scopes == frozenset({"workstream:write"})
    assert ops["workstream.get"].verb is Verb.ASK
    assert ops["workstream.list"].verb is Verb.FIND
    registered = {op.id for op in get_registry()}
    assert set(ops) <= registered
    assert {"workstream:read", "workstream:write"} <= set(scope_classes())


@pytest.fixture
def indexed_symbol() -> dict[str, Any]:
    return {
        "symbol": "handle_attach",
        "path": "arbora/api/ops/workstreams.py",
        "line": 264,
        "kind": "function",
    }


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R019.1")
async def test_code_graph_line_is_added_only_when_the_index_has_a_symbol(
    probing: Probe, indexed_symbol: dict[str, Any]
) -> None:
    probe = probing
    alice = caller("alice")
    # An empty index answers no item and never a refusal: no line.
    bare = (await ws.handle_attach(alice, ATTACH, OP))["value"]
    assert bare["status"] == "attached"
    assert "code_graph" not in bare["context"]
    assert probe.sent == 1

    # The index holds a symbol: the first attach of a new session carries one
    # line that names the code-intelligence reads, within 160 bytes.
    probe.items = [indexed_symbol]
    indexed = (
        await ws.handle_attach(alice, {**ATTACH, "harness_session_id": "s2"}, OP)
    )["value"]
    line = indexed["context"]["code_graph"]
    assert line == ws.CODE_GRAPH_LINE
    assert len(line.encode()) <= 160
    for name in ("eg.query.CodeContext", "eg.query.CodeNavigation", "query.uql"):
        assert name in line

    # A repeat attach still returns an empty context.
    again = (await ws.handle_attach(alice, {**ATTACH, "harness_session_id": "s2"}, OP))[
        "value"
    ]
    assert again["status"] == "already_attached" and again["context"] == {}


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R019.1")
async def test_full_context_with_the_line_stays_within_the_byte_limit(
    probing: Probe, indexed_symbol: dict[str, Any]
) -> None:
    probe = probing
    probe.items = [indexed_symbol]
    alice = caller("alice")
    await ws.handle_attach(alice, ATTACH, OP)
    await ws.handle_checkpoint(
        alice,
        {
            "harness_session_id": "s1",
            "workspace_root": "/w/repo",
            "summary": "x" * 2000,
            "run_ids": [f"r{index}" for index in range(32)],
        },
        OP,
    )
    for index in range(100):
        await ws.handle_attach(alice, {**ATTACH, "harness_session_id": f"s{index}"}, OP)
    joined = (
        await ws.handle_attach(alice, {**ATTACH, "harness_session_id": "final"}, OP)
    )["value"]
    context = joined["context"]
    assert context["code_graph"] == ws.CODE_GRAPH_LINE
    # The trim ran on the whole dict, the line included, and the total stayed.
    assert len(context["attached_sessions"]) == 16
    assert len(repr(context).encode()) <= ws.CONTEXT_BYTES


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R019.2")
async def test_probe_failure_denial_and_timeout_leave_the_attach_unchanged(
    probing: Probe, indexed_symbol: dict[str, Any]
) -> None:
    from arbora.api.errors import EngineRefusal

    probe = probing
    alice = caller("alice")
    probe.items = [indexed_symbol]
    baseline = (await ws.handle_attach(alice, ATTACH, OP))["value"]
    assert baseline["context"]["code_graph"] == ws.CODE_GRAPH_LINE

    failures = (
        # An engine without the method: engine_send refuses before it sends.
        OperationRefused(
            "UNAVAILABLE",
            {"reason": "the installed engine does not serve CodeNavigation"},
        ),
        EngineRefusal("PERMISSION_DENIED"),
        EngineRefusal("INVALID_ARGUMENT"),
    )
    for position, failure in enumerate(failures):
        probe.error = failure
        session = f"refused-{position}"
        value = (
            await ws.handle_attach(alice, {**ATTACH, "harness_session_id": session}, OP)
        )["value"]
        assert value["status"] == "attached"
        assert value["workstream"] == baseline["workstream"]
        assert "code_graph" not in value["context"]
        assert probe.sent == position + 2
        # The attach result and its idempotency are unchanged: the writes stand
        # and a repeat attach still answers already_attached.
        again = (
            await ws.handle_attach(alice, {**ATTACH, "harness_session_id": session}, OP)
        )["value"]
        assert again["status"] == "already_attached" and again["context"] == {}
    probe.error = None

    # A timeout: the probe waits at most CODE_PROBE_TIMEOUT_MS, then answers no
    # line and the attach stands.
    probe.delay = (ws.CODE_PROBE_TIMEOUT_MS + 100) / 1000
    value = (
        await ws.handle_attach(alice, {**ATTACH, "harness_session_id": "slow"}, OP)
    )["value"]
    assert value["status"] == "attached"
    assert "code_graph" not in value["context"]
    assert probe.sent == 5
