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
from collections.abc import AsyncIterator, Iterator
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
from arbora.agent_runs import AgentRunPort
from arbora.api.domain.agent_host.host_port_adapters import (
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
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.key_cache import JwksCache
from tests._model_door import bare_model
from tests._support import run_events
from tests.a2a._admitted import admitted_in
from tests.schema_pins import SchemaPins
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


def _asks_for_seeds(method: str, params: Any) -> bool:
    """Whether arbora asks which default approval rules the tenant holds already."""
    if method != "GetNodePropertiesBatch":
        return False
    return all(node.startswith("approval-rule-seeded:") for node in params["node_ids"])


def _about_rules(method: str, params: Any) -> Any:
    """What the engine says about approval rules: no operator wrote one here."""
    if method == "ApprovalGateResolve":
        return {"gate": "unresolved"}
    if _asks_for_seeds(method, params):
        return [[node, {"type": "ApprovalRuleSeed"}] for node in params["node_ids"]]
    return None


def _one_row(method: str) -> Any:
    if method == "Uql":
        return {"rows": [{"id": "node:one"}]}
    return [{"id": "node:one", "labels": ["Agent"]}]


class FakeClient(FakeEngine):
    """The fake engine client: audit, the generated method transport, WorkItems."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[str, Any, str | None]] = []
        #: The claims of the verified context the current append runs under.
        self.verified_claims: Any = None
        self.admin = FakeAudit(self)

    @contextlib.contextmanager
    def use_verified_context(self, context: Any, **_kwargs: Any) -> Iterator[None]:
        previous = self.verified_claims
        self.verified_claims = context
        try:
            yield
        finally:
            self.verified_claims = previous

    async def _send(
        self, method: str, params: Any, graph: str | None, **_kwargs: Any
    ) -> Any:
        rules = _about_rules(method, params)
        if rules is not None:
            return rules  # Not recorded: arbora asks it before every write.
        self.sent.append((method, params, graph))
        if method.startswith("Kv"):
            return self._kv(method, params)
        if method in {"Uql", "GetNodesByLabel"}:
            return _one_row(method)
        if method == "Decide":
            return self._autonomy_allow(params["request"])
        raise AssertionError(f"unexpected engine method {method}")

    #: The host service principal the sealed autonomy receipt names (the harness mints
    #: its process session for this person).
    service_principal = "person:one"
    #: The host service principal per tenant, for a harness that serves several.
    service_principals: dict[str, str] = {}

    def _autonomy_allow(self, request: dict[str, Any]) -> dict[str, Any]:
        """The sealed record that clears the autonomy gate for every operation (R867).

        The served harness exercises the operations, not the gate: the engine fake answers
        the typed ``autonomy_verdict`` question ``allow``. The gate itself is exercised by
        ``tests/test_autonomy_served.py``.
        """
        import hashlib

        principal = self.service_principals.get(
            request["tenant_id"], self.service_principal
        )
        digest = hashlib.sha256(principal.encode()).hexdigest()
        reading = {"verdict": "allow", "clean_outcomes": 3, "code": None}
        return {
            "records": [
                {
                    "caller_principal": f"principal:sha256:{digest}",
                    "tenant_id": request["tenant_id"],
                    "question": request["question"],
                    "inputs": {"params": request["params"]},
                    "record_id": "r1",
                    "record_digest": "d1",
                    "outcome": {"outcome": "advisory"},
                    "answer": {"type": "autonomy", "value": reading},
                }
            ]
        }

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


class FakePool[ClientT]:
    def __init__(self, client: ClientT) -> None:
        self.client = client

    async def connected_client(self, _context: Any, _graph: str) -> ClientT:
        return self.client

    @contextlib.asynccontextmanager
    async def bind(self, _context: Any, _graph: str) -> AsyncIterator[ClientT]:
        yield self.client


def _actor() -> ActorContext:
    return ActorContext(
        actor_id="person:one",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=SCOPES,
        credential_expires_at=int(time.time()) + 3600,
        session_ref="session:web-ui-one",
        used_by=SessionUse.REQUEST,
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
        HostPorts(
            decide=partial(agent_runs.decide_run, config=config),
            models=partial(agent_runs.resolve_model, config=config, door=bare_model),
            events=run_events(client),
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
            standing_reader=admitted_in("tenant:one"),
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
        bindings={
            "a2a": a2a,
            "engine": lambda: client,
            "task_plan_schema_pins": SchemaPins(),
        },
        fleet_effect=refused_fleet_effect,
    )
    host = build_host_context()
    install_gateway_application(
        invocation,
        gateway=host.gateway,
        fleet=FleetState(),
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
    # The autonomy verdict ask is not the operation's own call.
    # A run first looks whether all agents are stopped, for its person and for everybody.
    assert [
        method for method, _params, _graph in client.sent if method != "Decide"
    ] == ["KvGet", "KvGet", "Uql", "GetNodesByLabel"]


@pytest.fixture
def plans(monkeypatch: pytest.MonkeyPatch) -> Any:
    """In-memory plan leases and effect journal, so a destructive call can confirm."""
    from tests.api._served_support import confirmable_invocation

    return confirmable_invocation(monkeypatch)


@pytest.mark.spec("ARBORA-OPS-R844", "ARBORA-OPS-R845", "ARBORA-OPS-R846")
@pytest.mark.usefixtures("plans")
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

    # Deleting is destructive: the first call answers with a plan, the second runs it.
    preview = _call(
        app, "memory.delete", {"key": "note-1"}, **{"Idempotency-Key": "mem-5"}
    )
    assert preview.json()["error"]["code"] == "CONFIRMATION_REQUIRED", preview.text
    ref = preview.json()["error"]["details"]["plan_ref"]
    deleted = _value(
        _call(
            app,
            "memory.delete",
            {"key": "note-1"},
            **{"Idempotency-Key": "mem-5", "Arbora-Plan-Ref": ref},
        )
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


@pytest.mark.spec("ARBORA-OPS-R844.2")
@pytest.mark.parametrize("packed", [0, [1], "text", None])
def test_bytes_that_hold_no_properties_are_never_stored(packed: Any) -> None:
    import msgpack

    given = {"properties_msgpack": list(msgpack.packb(packed))}
    assert mask_persisted_arguments("eg.graph.CreateNodeIfAbsent", given) is None


@pytest.mark.spec("ARBORA-OPS-R844.2")
@pytest.mark.parametrize(
    ("op_id", "name"),
    [
        ("eg.graph.CreateNodeIfAbsent", "properties_msgpack"),
        ("eg.graph.CompareAndSetNodeFields", "updates_msgpack"),
    ],
)
def test_the_writes_of_single_nodes_mask_their_own_field(op_id: str, name: str) -> None:
    import msgpack

    packed = list(msgpack.packb({"note": f"token {_SECRET}"}))
    masked = mask_persisted_arguments(op_id, {name: packed})
    assert masked is not None and _SECRET.encode() not in bytes(masked[name])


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


def _refused_task_list(served: Any, code: str) -> tuple[Any, list[dict[str, Any]]]:
    """The answer to a task list that the engine refuses with ``code``, and its calls."""
    from medulla import EngineResponseError

    app, client = served
    calls: list[dict[str, Any]] = []

    def refused(**request: Any) -> Any:
        calls.append(request)
        raise EngineResponseError(code, "graph 'tenant__acme' names a tenant")

    client.work_items.list = refused
    return _call(app, "agents.tasks.list", {"limit": 50}), calls


@pytest.mark.spec("ARBORA-OPS-R009.13")
def test_a_graph_that_is_still_opening_is_answered_as_try_again(served: Any) -> None:
    response, calls = _refused_task_list(served, "PARTIAL_MATERIALIZATION")

    assert response.status_code == 503, response.text
    assert response.headers["Retry-After"] == "1"
    error = response.json()["error"]
    assert (error["code"], error["retryable"]) == ("PARTIAL_MATERIALIZATION", True)
    assert error["message"] == "The graph is still opening, try again"
    assert "tenant__acme" not in response.text
    # The engine client repeats within its own limit; arbora adds no second loop.
    assert len(calls) == 1


@pytest.mark.spec("ARBORA-OPS-R009.13")
def test_an_unreadable_graph_is_not_offered_for_a_repeat(served: Any) -> None:
    response, _calls = _refused_task_list(served, "GRAPH_UNREADABLE")

    assert response.status_code == 500, response.text
    assert "Retry-After" not in response.headers
    error = response.json()["error"]
    assert (error["code"], error["retryable"]) == ("GRAPH_UNREADABLE", False)
    assert "trying again does not help" in error["message"]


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


def _scoped_actor(actor_id: str, tenant_id: str) -> ActorContext:
    """One verified human actor of one tenant (ARBORA-OPS-R021.4.5.1.2.1)."""
    return ActorContext(
        actor_id=actor_id,
        actor_type=ActorType.HUMAN,
        tenant_id=tenant_id,
        authenticated=True,
        roles=SCOPES,
        credential_expires_at=int(time.time()) + 3600,
        session_ref=f"session:{actor_id}",
        used_by=SessionUse.REQUEST,
    )


def _task_row(*, tenant: str, owner_ref: str, task_id: str) -> dict[str, Any]:
    """One canonical A2A WorkItem row of one tenant, held on the control graph."""
    return {
        "tenant": tenant,
        "work_item_id": "workitem:orchestrator:" + task_id,
        "status": "submitted",
        "input_ref": "input",
        "version": 1,
        "updated_at_ms": 1,
        "kind": "orchestrator_task",
        "effect_phase": "unstarted",
        "metadata": {
            "a2a_schema": "arbora-a2a-unary-v1",
            "a2a_owner_ref": owner_ref,
            "a2a_context_id": "a2a-context-" + "d" * 64,
        },
    }


class _ScopedFakeWorkItems:
    """EG WorkItems: the engine's per-row tenant filter over the verified claims.

    A read under a caller principal is denied — the deployed door's tenant
    role has no read of the control graph — while a read under the process
    principal is admitted and filtered by the verified tenant of the request
    claims (ARBORA-OPS-R021.4.5.1.2.1). Every read records its claims.
    """

    def __init__(self, owner: Any) -> None:
        self._owner = owner

    def _claims(self) -> dict[str, Any]:
        claims = self._owner.verified_claims
        assert isinstance(claims, dict)
        return claims

    def _read_claims(self) -> dict[str, Any]:
        from medulla import EngineResponseError

        claims = self._claims()
        self._owner.reads.append(dict(claims))
        if claims["principal"] in self._owner.caller_principals:
            raise EngineResponseError(
                "ACCESS_DENIED",
                "verified principal lacks Read access to graph '__control__'",
            )
        return claims

    async def get(self, *, tenant: str, work_item_id: str) -> dict[str, Any] | None:
        claims = self._read_claims()
        assert tenant == claims["tenant"]
        for row in self._owner.rows:
            if (
                row["tenant"] == claims["tenant"]
                and row["work_item_id"] == work_item_id
            ):
                return dict(row)
        return None

    async def list(
        self,
        *,
        tenant: str,
        kind: str,
        metadata_match: dict[str, Any] | None = None,
        cursor: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        claims = self._read_claims()
        assert tenant == claims["tenant"]
        match = dict(metadata_match or {})
        items = [
            dict(row)
            for row in self._owner.rows
            if row["tenant"] == claims["tenant"]
            and row["kind"] == kind
            and all(row["metadata"].get(key) == value for key, value in match.items())
        ]
        return {"items": items[:limit], "next_cursor": None}

    async def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        claims = self._claims()
        self._owner.submits.append(dict(claims))
        return {
            "work_item_id": "workitem:orchestrator:a2a-" + "c" * 64,
            "created": True,
        }


class _ScopedFakeClient:
    """The pooled client whose WorkItems answer under the verified claims."""

    def __init__(
        self, rows: list[dict[str, Any]], caller_principals: frozenset[str]
    ) -> None:
        self.rows = rows
        self.caller_principals = caller_principals
        #: The wire claims of every WorkItem read, in order.
        self.reads: list[dict[str, Any]] = []
        #: The wire claims of every WorkItem submit.
        self.submits: list[dict[str, Any]] = []
        self.verified_claims: Any = None
        self.work_items = _ScopedFakeWorkItems(self)

    async def supports(self, _operation: str) -> bool:
        """An engine that records no submitter: the task authority compares the owner."""
        return False

    @contextlib.contextmanager
    def use_verified_context(self, claims: Any) -> Iterator[None]:
        previous = self.verified_claims
        self.verified_claims = claims
        try:
            yield
        finally:
            self.verified_claims = previous


def _scoped_served(
    monkeypatch: pytest.MonkeyPatch, client: _ScopedFakeClient, *, minted: bool = True
) -> tuple[Any, Any, Any]:
    """The door's process session, a caller session and the served engine.

    Returns ``(engine, authority, caller_a)``. A host composed without a
    minted process session (``minted=False``) fails closed on the task reads.
    """
    from arbora.mcp_server.served_engine import ServedEngine, no_process_session

    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-ki1-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:ki1-fixture")
    config = RuntimeConfig()
    process = request_identity.mint_graph_session(
        _scoped_actor("person:door", "tenant:a"), config
    )
    engine = ServedEngine(
        FakePool(client),
        process_session=(lambda: process) if minted else no_process_session,
    )
    authority = WorkItemA2AAuthority(
        lambda: engine, origins=RunOriginRegistry(), config=config
    )
    caller_a = request_identity.mint_graph_session(
        _scoped_actor("person:caller-a", "tenant:a"), config
    )
    return engine, authority, caller_a


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
async def test_task_reads_run_under_the_process_identity_scoped_to_the_caller_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The door's task reads answer under the process identity for the caller's tenant.

    The deployed door denied ``agents.tasks.list``: the task authority's
    WorkItem read ran under the caller's own session and the engine denied a
    tenant role's read of the control graph. The read now resolves the door's
    process identity scoped to the caller's verified tenant — and tenant A
    never lists or reads tenant B's WorkItems.
    """
    from arbora.security.session import use_session

    task_a = "a2a-" + "a" * 64
    task_b = "a2a-" + "b" * 64
    client = _ScopedFakeClient([], frozenset({"person:caller-a", "person:caller-b"}))
    engine, authority, caller_a = _scoped_served(monkeypatch, client)
    caller_b = request_identity.mint_graph_session(
        _scoped_actor("person:caller-b", "tenant:b"), RuntimeConfig()
    )
    client.rows.extend(
        [
            _task_row(
                tenant="tenant:a",
                owner_ref=WorkItemA2AAuthority._owner_ref(caller_a),
                task_id=task_a,
            ),
            _task_row(
                tenant="tenant:b",
                owner_ref=WorkItemA2AAuthority._owner_ref(caller_b),
                task_id=task_b,
            ),
        ]
    )

    with use_session(caller_a):
        tasks, cursor = await authority.list(cursor=None, limit=10)
        assert cursor is None
        assert [task.id for task in tasks] == [task_a]
        # Tenant A never reads tenant B's WorkItems under the process identity.
        assert await authority.get(task_b) is None
        assert (await authority.get(task_a)).id == task_a
    with use_session(caller_b):
        tasks, cursor = await authority.list(cursor=None, limit=10)
        assert cursor is None
        assert [task.id for task in tasks] == [task_b]
        assert await authority.get(task_a) is None

    # Every read resolved the door's process identity scoped to the caller's
    # verified tenant: these are the reads a caller's own session is denied.
    assert client.reads
    assert all(claims["principal"] == "person:door" for claims in client.reads)
    assert {claims["tenant"] for claims in client.reads} == {"tenant:a", "tenant:b"}


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
async def test_work_item_writes_stay_under_the_caller_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every WorkItem write resolves the caller's own session, never the process.

    The scoped read is bound to the task authority's read verbs: Submit and
    every other write keep the caller's verified claims, the engine's own
    WorkItem surface keeps the caller for every other consumer, and a read
    with no minted process session fails closed.
    """
    from arbora.security.session import SessionRequiredError, use_session

    client = _ScopedFakeClient([], frozenset({"person:caller-a"}))
    engine, authority, caller_a = _scoped_served(monkeypatch, client)

    with use_session(caller_a):
        authority._submit_admission(
            authority.work_engine(),
            caller_a,
            WorkItemA2AAuthority._owner_ref(caller_a),
            kind="orchestrator_task",
            idempotency_key="ki1-write",
        )
        # The submitted WorkItem's claims carry the caller principal.
        assert client.submits
        assert client.submits[0]["principal"] == "person:caller-a"
        assert client.submits[0]["tenant"] == "tenant:a"
        # The engine's own WorkItem surface keeps the caller for the other
        # consumers: a read through it under the caller is denied.
        from medulla import EngineResponseError

        with pytest.raises(EngineResponseError):
            engine.work_items.list(tenant="tenant:a", kind="orchestrator_task")

    # A host without a minted process session fails closed on the read.
    cold_client = _ScopedFakeClient([], frozenset({"person:caller-a"}))
    _, cold_authority, _ = _scoped_served(monkeypatch, cold_client, minted=False)
    with use_session(caller_a):
        with pytest.raises(SessionRequiredError):
            await cold_authority.list(cursor=None, limit=10)
