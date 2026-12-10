"""The served process mounts the operation-invoke API the web UI calls.

The test composes the served invocation the ``arbora`` entry point composes,
installs it as the gateway application, mounts the graph routes the web UI
co-service mounts, and then calls over HTTP each operation shape the web UI
host parses: ``POST /api/v1/ops/<op_id>`` returning ``{"ok": true, "result":
{"value": ...}}``. The engine is a fake client: WorkItems, typed batches and
the generated method transport only.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from meristem.host_ports import HostPorts

from arbora import agent_runs
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.routing import OrchestratorA2ARouter
from arbora.a2a.service import A2AService
from arbora.access.action_policy import ActionPolicies
from arbora.access.approval import ApprovalDecisions
from arbora.agent_runs import AgentRunPort
from arbora.api.domain.agent_host.host_port_adapters import (
    HostPortsBinding,
    HostPortsSlot,
)
from arbora.api.invoke.privacy import mask_persisted_arguments
from arbora.core.settings import RuntimeConfig
from arbora.fleet.state import FleetState
from arbora.mcp_server import runtime as mcp_runtime
from arbora.mcp_server.composition import install_gateway_application
from arbora.mcp_server.host_caches import build_host_caches
from arbora.mcp_server.host_context import build_host_context
from arbora.mcp_server.served_invocation import (
    compose_served_invocation,
    refused_fleet_effect,
)
from arbora.run_origin import RunOriginRegistry
from arbora.security import request_identity
from arbora.security.actor_context import ActorContext, ActorType
from arbora.security.key_cache import JwksCache
from tests._support import run_events
from tests.test_agents_run_end_to_end import FakeEngine

SCOPES = (
    "kg:read",
    "kg:write",
    "kv:read",
    "kv:write",
    "node:read",
    "query:unified",
    "registry:read",
)


class FakeAudit:
    """The engine audit ledger: a reservation, then its linked outcome."""

    def __init__(self, owner: Any = None) -> None:
        self.entries: list[dict[str, Any]] = []
        self.evidence: list[dict[str, str] | None] = []
        self.reservations: dict[Any, int] = {}
        #: The client that answers the append, for the tenant it records for.
        self.owner = owner

    def _graph(self) -> str:
        """The graph the engine records on: the verified tenant of the call."""
        claims = getattr(self.owner, "verified_claims", None)
        tenant = claims.get("tenant") if isinstance(claims, dict) else None
        return tenant if isinstance(tenant, str) and tenant else "tenant:one"

    def _reservation(self, fields: dict[str, Any], seq: int, reserved: bool) -> int:
        """The engine links an outcome to the reservation of its own request id."""
        request = fields.get("request_id")
        if reserved:
            self.reservations[request] = seq
        return self.reservations.get(request, seq - 1)

    async def audit_append(
        self, *, evidence: dict[str, str] | None = None, **fields: Any
    ) -> dict[str, Any]:
        seq = len(self.entries)
        self.evidence.append(evidence)
        self.entries.append(fields)
        reserved = fields["status"] == "reserved"
        reservation = self._reservation(fields, seq, reserved)
        return {
            "graph": fields["tenant"] if "tenant" in fields else self._graph(),
            "seq": seq,
            "reservation_seq": seq if reserved else reservation,
            "outcome_seq": None if reserved else seq,
            "replayed": False,
            "entry_sha256": "0" * 64,
        }


class FakeClient(FakeEngine):
    """The fake engine client: audit, the generated method transport, WorkItems."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[str, Any, str | None]] = []
        #: The claims of the verified context the current append runs under.
        self.verified_claims: Any = None
        self.admin = FakeAudit(self)

    @contextlib.contextmanager
    def use_verified_context(self, claims: Any) -> Iterator[None]:
        previous = self.verified_claims
        self.verified_claims = claims
        try:
            yield
        finally:
            self.verified_claims = previous

    async def _send(
        self, method: str, params: Any, graph: str | None, **_kwargs: Any
    ) -> Any:
        self.sent.append((method, params, graph))
        if method.startswith("Kv"):
            return self._kv(method, params)
        if method == "Uql":
            return {"rows": [{"id": "node:one"}]}
        if method == "GetNodesByLabel":
            return [{"id": "node:one", "labels": ["Agent"]}]
        raise AssertionError(f"unexpected engine method {method}")

    def _kv(self, method: str, params: Any) -> Any:
        """EG KV semantics: versioned entries, CAS, prefix scan, delete."""
        store = self.__dict__.setdefault("kv", {})
        key = (params["namespace"], params.get("key"), bool(params.get("shared")))
        if method == "KvGet":
            return store.get(key)
        if method == "KvPut":
            version = (store.get(key) or {"version": 0})["version"] + 1
            store[key] = {"value": params["value"], "version": version}
            return {"version": version}
        if method == "KvCas":
            current = (store.get(key) or {"version": 0})["version"]
            if current != params["expected_version"]:
                return {"swapped": False, "version": current}
            store[key] = {"value": params["new"], "version": current + 1}
            return {"swapped": True, "version": current + 1}
        if method == "KvScan":
            rows = [
                {"key": k[1], **entry}
                for k, entry in sorted(store.items())
                if k[0] == params["namespace"]
                and k[2] == bool(params.get("shared"))
                and k[1].startswith(params["prefix"])
            ]
            return {"entries": rows[: params["limit"]], "next_cursor": None}
        if method == "KvDelete":
            return store.pop(key, None) is not None
        raise AssertionError(method)


class FakePool:
    def __init__(self, client: FakeClient) -> None:
        self.client = client

    async def connected_client(self, _context: Any, _graph: str) -> FakeClient:
        return self.client


def _actor() -> ActorContext:
    return ActorContext(
        actor_id="person:one",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=SCOPES,
        credential_expires_at=int(time.time()) + 3600,
        session_ref="session:web-ui-one",
    )


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    client = FakeClient()
    yield from _served(tmp_path, monkeypatch, client, FakePool(client))


def _served(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client: FakeClient, pool: Any
) -> Iterator[tuple[Any, FakeClient]]:
    """Compose the served API over ``pool``; ``client`` answers the host ports."""
    registry = tmp_path / "models.json"
    registry.write_text(json.dumps({"default": "test"}), encoding="utf-8")
    # The host composition root reads its own view from the environment; the
    # fixture's units share one view built after these overrides are in place.
    monkeypatch.setenv("MODEL_REGISTRY_PATH", str(registry))
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:fixture")
    config = RuntimeConfig()
    # The identity gate needs a configured verifier; the verification is faked.
    monkeypatch.setenv("AUTH_JWT_JWKS_URI", "https://identity.invalid/jwks")

    async def credential_owner(credential: str, **_kw) -> ActorContext:
        assert credential == "fixture-verified"  # sanitizer:ignore - synthetic
        return _actor()

    monkeypatch.setattr(request_identity, "actor_from_bearer_token", credential_owner)

    async def library_entry(_context: Any, _agent: str) -> dict[str, Any]:
        # The named agent's graph definition: it uses no definition-bound skill.
        return {"skills": []}

    monkeypatch.setattr("arbora.api.ops.agent_library.current_entry", library_entry)
    ports = HostPortsSlot()
    ports.bind(
        HostPortsBinding(
            HostPorts(
                decide=partial(agent_runs.decide_run, config=config),
                models=partial(agent_runs.resolve_model, config=config),
                events=run_events(client),
            ),
            None,
        )
    )
    process = request_identity.mint_graph_session(_actor(), config)
    a2a = A2AService(
        authority=WorkItemA2AAuthority(
            lambda: client,
            origins=(origins := RunOriginRegistry()),
            ports=ports,
            executor=AgentRunPort(origins=origins, ports=ports, config=config),
            config=config,
        ),
        router=OrchestratorA2ARouter(lambda: client),
        config=config,
    )
    invocation = compose_served_invocation(
        config=config,
        keys=JwksCache(config),
        pool=pool,
        graph=process.graph,
        process_session=lambda: process,
        action_policies=ActionPolicies(),
        bindings={"a2a": a2a, "engine": lambda: client},
        fleet_effect=refused_fleet_effect,
    )
    host = build_host_context()
    install_gateway_application(
        invocation,
        gateway=host.gateway,
        fleet=FleetState(),
        approvals=ApprovalDecisions(),
        engine_provider=lambda: client,
        caches=build_host_caches(config),
    )
    from arbora.gateway.graph_api import register_graph_routes

    app = FastAPI()
    register_graph_routes(app, host)
    yield app, client
    install_gateway_application(
        gateway=host.gateway,
        fleet=FleetState(),
        approvals=ApprovalDecisions(),
        engine_provider=lambda: None,
        caches=build_host_caches(config),
    )


async def _post(
    app: Any, op_id: str, params: dict[str, Any], **headers: str
) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://served"
    ) as http:
        return await http.post(
            f"/api/v1/ops/{op_id}",
            json=params,
            headers={"Authorization": "Bearer fixture-verified", **headers},
        )


def _call(app: Any, op_id: str, params: dict[str, Any], **headers: str) -> Any:
    return asyncio.run(_post(app, op_id, params, **headers))


def _value(response: httpx.Response) -> Any:
    """What the web UI host's ``operation_value`` returns for this response."""
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload.get("ok") is not False, payload
    result = payload.get("result", payload)
    return result["value"] if isinstance(result, dict) and "value" in result else result


@pytest.mark.usefixtures("default_agent_registered")
@pytest.mark.spec("ARBORA-HOST-R001.2.3")
def test_served_api_answers_the_web_ui_operations(served: Any) -> None:
    app, client = served

    task = _value(
        _call(
            app,
            "agents.run",
            {
                "message": {
                    "role": "user",
                    "messageId": "message-ui",
                    "parts": [{"kind": "text", "text": "say hello"}],
                    "metadata": {"agent_name": "helper"},
                }
            },
            **{"Idempotency-Key": "ui-run-1"},
        )
    )
    assert task["status"]["state"] == "completed"

    rows = _value(_call(app, "query.uql", {"text": "MATCH (n) RETURN n", "params": {}}))
    assert rows == {"rows": [{"id": "node:one"}]}

    nodes = _value(
        _call(
            app,
            "eg.graph.GetNodesByLabel",
            {"label": "Agent", "after": None, "limit": 100},
        )
    )
    assert nodes == [{"id": "node:one", "labels": ["Agent"]}]
    assert [method for method, _params, _graph in client.sent] == [
        "Uql",
        "GetNodesByLabel",
    ]


@pytest.mark.spec("ARBORA-OPS-R844", "ARBORA-OPS-R845", "ARBORA-OPS-R846")
def test_served_memory_operations_round_trip_over_eg_kv(served: Any) -> None:
    """The web UI's memory.* calls reach EG KV under the caller's session."""
    app, client = served
    missing = _value(_call(app, "memory.read", {"key": "note-1"}))
    assert missing["found"] is False and missing["version"] == 0

    written = _value(
        _call(
            app,
            "memory.write",
            {"key": "note-1", "value": {"text": "hi"}},
            **{"Idempotency-Key": "mem-1"},
        )
    )
    assert written == {
        "key": "note-1",
        "namespace": "default",
        "scope": "principal",
        "swapped": True,
        "version": 1,
    }
    read = _value(_call(app, "memory.read", {"key": "note-1"}))
    assert read["found"] is True
    assert read["value"] == {"text": "hi"} and read["version"] == 1

    stale = _value(
        _call(
            app,
            "memory.write",
            {"key": "note-1", "value": {"text": "old"}, "expected_version": 0},
            **{"Idempotency-Key": "mem-2"},
        )
    )
    assert stale["swapped"] is False and stale["version"] == 1
    fresh = _value(
        _call(
            app,
            "memory.write",
            {"key": "note-1", "value": {"text": "new"}, "expected_version": 1},
            **{"Idempotency-Key": "mem-3"},
        )
    )
    assert fresh["swapped"] is True and fresh["version"] == 2

    listed = _value(_call(app, "memory.list", {}))
    assert [(e["key"], e["value"], e["version"]) for e in listed["entries"]] == [
        ("note-1", {"text": "new"}, 2)
    ]
    # Keys are namespaced memory/<namespace>/<key> in EG.
    put = next(p for m, p, _g in client.sent if m == "KvPut")
    assert (put["namespace"], put["key"], put["shared"]) == (
        "memory",
        "default/note-1",
        False,
    )

    # Writing the shared namespace needs kv:shared:write, which this caller lacks.
    shared = _call(
        app,
        "memory.write",
        {"key": "team", "value": {}, "scope": "shared"},
        **{"Idempotency-Key": "mem-4"},
    )
    assert shared.status_code == 403, shared.text
    assert shared.json()["error"]["code"] == "SCOPE_REQUIRED"

    deleted = _value(
        _call(app, "memory.delete", {"key": "note-1"}, **{"Idempotency-Key": "mem-5"})
    )
    assert deleted["deleted"] is True
    assert _value(_call(app, "memory.read", {"key": "note-1"}))["found"] is False


@pytest.mark.spec("ARBORA-HOST-R001.2.3")
@pytest.mark.asyncio
async def test_served_mcp_surface_lists_the_intent_verbs_and_finds(
    served: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = request_identity.mint_graph_session(_actor(), RuntimeConfig())
    host = build_host_context()
    host.authority.bind_session(process)
    _args, mcp, _middlewares = mcp_runtime._build_server(bootstrap=False, host=host)

    listed = {tool.name for tool in await mcp.list_tools()}
    found = await mcp.call_tool("find", {"intent": "list graph nodes with a label"})

    assert {"find", "ask", "act"} <= listed
    text = "".join(getattr(part, "text", "") for part in found.content)
    assert text and '"error"' not in text, text


_SECRET = (
    "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
)  # sanitizer:ignore - synthetic


@pytest.mark.spec("ARBORA-OPS-R844.1")
def test_served_writes_mask_secret_bearing_payloads(served: Any) -> None:
    """memory.write and eg.graph.AddEdge store the masked payload, never the secret."""
    import msgpack

    app, _client = served
    written = _call(
        app,
        "memory.write",
        {"key": "note-secret", "value": {"text": f"token {_SECRET}"}},
        **{"Idempotency-Key": "mask-1"},
    )
    assert written.status_code == 200, written.text
    stored = _value(_call(app, "memory.read", {"key": "note-secret"}))
    assert _SECRET not in json.dumps(stored)
    assert "REDACTED" in json.dumps(stored["value"])

    packed = msgpack.packb({"note": f"token {_SECRET}"})
    masked = mask_persisted_arguments(
        "eg.graph.AddEdge",
        {
            "source_id": "node:one",
            "target_id": "node:two",
            "properties_msgpack": list(packed),
        },
    )
    assert masked is not None
    assert _SECRET.encode() not in bytes(masked["properties_msgpack"])
    decoded = msgpack.unpackb(bytes(masked["properties_msgpack"]), raw=False)
    assert "REDACTED" in decoded["note"]
    assert masked["source_id"] == "node:one"
    assert (
        mask_persisted_arguments("eg.graph.AddEdge", {"properties_msgpack": [193]})
        is None
    )


@pytest.mark.spec("ARBORA-OPS-R844.2")
def test_node_and_batch_writes_mask_secret_bearing_properties() -> None:
    """eg.graph.AddNode and eg.graph.ApplyMutation persist masked content only."""
    import msgpack

    packed = msgpack.packb({"note": f"token {_SECRET}"})
    node = mask_persisted_arguments(
        "eg.graph.AddNode", {"node_id": "node:one", "properties_msgpack": list(packed)}
    )
    assert node is not None
    assert _SECRET.encode() not in bytes(node["properties_msgpack"])
    decoded = msgpack.unpackb(bytes(node["properties_msgpack"]), raw=False)
    assert "REDACTED" in decoded["note"]
    assert node["node_id"] == "node:one"
    assert (
        mask_persisted_arguments("eg.graph.AddNode", {"properties_msgpack": [193]})
        is None
    )

    batch = mask_persisted_arguments(
        "eg.graph.ApplyMutation",
        {"event_type": "upsert", "query": f"SET n.note = 'token {_SECRET}'"},
    )
    assert batch is not None
    assert _SECRET not in batch["query"]
    assert "REDACTED" in batch["query"]
    assert batch["event_type"] == "upsert"


class LoopBoundClient(FakeClient):
    """A fake engine client bound to the loop that connected it, as the real one is."""

    def __init__(self, **_connect: Any) -> None:
        super().__init__()
        self.loop = asyncio.get_running_loop()

    async def _send(
        self, method: str, params: Any, graph: str | None, **kwargs: Any
    ) -> Any:
        assert asyncio.get_running_loop() is self.loop, "driven from a foreign loop"
        return await super()._send(method, params, graph, **kwargs)

    async def close(self) -> None:
        assert asyncio.get_running_loop() is self.loop


@pytest.mark.spec("ARBORA-HOST-R001.2.6")
def test_two_running_loops_each_drive_their_own_engine_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A graph-bound served operation answers on two loops that run at once.

    The serving loop keeps running while a second loop serves the same
    operation. With one client per graph, the second loop was handed the
    serving loop's client and every graph-bound operation answered INTERNAL
    (``live client belongs to another event loop``). Each loop now connects
    and drives its own client.
    """
    import threading

    from arbora.epistemic import EpistemicClientPool

    connected: list[LoopBoundClient] = []

    async def connect(**kwargs: Any) -> Any:
        engine = LoopBoundClient(**kwargs)
        connected.append(engine)
        return engine

    pool = EpistemicClientPool(connect)
    composed = _served(tmp_path, monkeypatch, FakeClient(), pool)
    app, _host_client = next(composed)
    params = {"label": "Agent", "after": None, "limit": 100}
    serving = asyncio.new_event_loop()
    thread = threading.Thread(target=serving.run_forever, daemon=True)
    thread.start()
    try:
        first = asyncio.run_coroutine_threadsafe(
            _post(app, "eg.graph.GetNodesByLabel", params), serving
        ).result()
        # The serving loop is still running while a second loop serves.
        assert serving.is_running()
        second = _call(app, "eg.graph.GetNodesByLabel", params)
        again = asyncio.run_coroutine_threadsafe(
            _post(app, "eg.graph.GetNodesByLabel", params), serving
        ).result()
    finally:
        serving.call_soon_threadsafe(serving.stop)
        thread.join()
        serving.close()
        with contextlib.suppress(StopIteration):
            next(composed)
    for response in (first, second, again):
        assert _value(response) == [{"id": "node:one", "labels": ["Agent"]}]
    # One client per loop: the serving loop reused its own, the second loop
    # connected its own, and every send ran on the loop that connected it.
    loops = {engine.loop for engine in connected}
    assert len(connected) == 2 and len(loops) == 2
    assert serving in loops
    assert sum(len(engine.sent) for engine in connected) == 3


@pytest.mark.spec("ARBORA-OPS-R009.11")
def test_a_served_task_list_denied_by_the_engine_answers_access_denied_not_internal(
    served: Any,
) -> None:
    """An engine refusal on the task authority's WorkItem read keeps its code.

    The task authority reads WorkItems through the blocking bridge, so the
    engine client's own ``EngineResponseError`` reaches the invoke pipeline
    untyped. The deployed door answered it ``INTERNAL``: a signed-in person
    listing their tasks saw "Request refused" instead of the engine's denial.
    """
    from medulla import EngineResponseError

    app, client = served

    def denied(**_request: Any) -> Any:
        raise EngineResponseError(
            "ACCESS_DENIED",
            "verified principal lacks Read access to graph '__control__'",
        )

    client.work_items.list = denied
    response = _call(app, "agents.tasks.list", {"limit": 50})

    assert response.status_code == 403, response.text
    error = response.json()["error"]
    assert error["code"] == "ACCESS_DENIED"
    assert error["source"] == "engine"
    # The engine's diagnostic detail stays in the server log.
    assert "__control__" not in response.text
