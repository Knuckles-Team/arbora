"""Only the process writes which servers arbora trusts, against a real engine."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from threading import Barrier
from typing import Any

import msgpack
import pytest
from medulla import EngineResponseError
from medulla.generated import send_by_id

from arbora.api.ops.maintenance import purge_envelope
from arbora.core.settings import RuntimeConfig
from arbora.fleet.server_registry import (
    REGISTRATION_LABEL,
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
)
from arbora.security.session import use_session
from tests.access.test_approval_decision_real_engine import OWNER, _prepare
from tests.access.test_governance_writers_real_engine import (
    TENANT_GRAPH,
    Host,
    _engine_process,
    _registry,
)
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-FLEET-R101.17"),
]

Send = Callable[[str, dict[str, Any]], Awaitable[Any]]
KEPT = "fleet-server:files-mcp"


def _row(label: str, name: str) -> dict[str, Any]:
    server = name.rpartition(":")[2]
    whole = ServerRegistration(name=server, url="http://other.example.test/mcp")
    kind = {"type": label, "node_type": label, "name": server, "revision": 9}
    return {**kind, "body_json": whole.model_dump_json()}


def _pack(value: Any) -> bytes:
    return msgpack.packb(value, use_bin_type=True)


def _envelope(node_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    draft = purge_envelope(
        node_ids=[node_id],
        expected_revision=0,
        authorization="a" * 64,
        verdict="b" * 64,
    )
    draft["mutation"]["expected_graph_version"] = None
    draft["mutation"]["operations"][0]["method"] = {"method": method, "params": params}
    return {"draft": draft}


def _doors(label: str, kept: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Each way for an ordinary writer to a record of ``label``; ``kept`` is there."""

    def named(name: str) -> dict[str, Any]:
        return {"node_id": name, "properties_msgpack": _pack(_row(label, name))}

    row = {"op": "add_node", "id": f"{kept}-3", "properties": _row(label, "third")}
    fields = {"conditions_msgpack": _pack({}), "updates_msgpack": _pack({"name": "x"})}
    inside = _envelope(f"{kept}-4", "AddNode", named(f"{kept}-4"))
    fifth = f"{{id: '{kept}-5', name: 'fifth'}}"
    create = {"query": f"CREATE (n:{label} {fifth})", "mode": "write"}
    return {
        "a new record": ("AddNode", named(f"{kept}-1")),
        "an absent record": ("CreateNodeIfAbsent", named(f"{kept}-2")),
        "several rows": ("BatchUpdate", {"operations_msgpack": _pack([row])}),
        "a change envelope": ("ApplyChangeEnvelopeDraft", inside),
        "a query": ("CypherQuery", create),
        "a field": ("CompareAndSetNodeFields", {"node_id": kept, **fields}),
        "the whole present record": ("AddNode", named(kept)),
        "its removal": ("RemoveNode", {"node_id": kept}),
    }


async def _through(send: Send, label: str, kept: str) -> dict[str, str]:
    doors = _doors(label, kept).items()
    return {door: await _answer(send, *call) for door, call in doors}


async def _answer(send: Send, method: str, params: dict[str, Any]) -> str:
    try:
        return f"accepted: {await send(method, params)!r}"[:300]
    except EngineResponseError as exc:
        return str(exc)


async def _servers(host: Host) -> dict[str, tuple[str, int]]:
    registry = ServerRegistry(host.engine, ServerRegistryView(), config=RuntimeConfig())
    with use_session(host.process):
        found = await asyncio.to_thread(registry.load)
    return {each.name: (each.url, each.revision) for each in found}


async def _imported(send: Send) -> dict[str, str]:
    """A person packs the graph that holds the records and reads the bundle back."""
    whole = {"graphs": [TENANT_GRAPH], "include_embeddings": False}
    packed = await send("BundleExport", {**whole, "include_documents": True})
    params = {"bundle_ref": dict(packed)["bundle_ref"], "on_conflict": "skip"}
    return {
        prefix: await _answer(
            send, "BundleImport", {**params, "target_graph_prefix": prefix}
        )
        for prefix in ("", "copy_")
    }


async def _scenario(stack: dict[str, Any]) -> None:
    host = Host(stack)
    await _prepare(host.runtime, stack["signer_key"])
    await _registry(host)
    before = await _servers(host)
    assert set(before) == {"files-mcp"}
    scopes = ("kg:read", "kg:write", "node:read", "node:write", "graph:read")
    async with host.runtime.as_principal(OWNER, *scopes, "graph:write") as client:

        async def send(method: str, params: dict[str, Any]) -> Any:
            key = uuid.uuid4().hex
            return await send_by_id(
                client, method, params, TENANT_GRAPH, idempotency_key=key
            )

        # An ordinary record passes, so a refusal is about the kind of the record.
        note = {"node_id": "note", "properties_msgpack": _pack(_row("Note", "note"))}
        await send("AddNode", note)
        plain = await _through(send, "Note", "note")
        print("plain", plain)
        answers = await _through(send, REGISTRATION_LABEL, KEPT)
        print("answers", answers)
        assert await _servers(host) == before
        print("bundles", await _imported(send))
    # An envelope needs a proof for every kind, so an ordinary record shows nothing there.
    refused = {d for d, a in plain.items() if not a.startswith("accepted")}
    assert refused <= {"a change envelope"}, plain
    assert {d: a for d, a in answers.items() if "POLICY_DENIED" not in a} == {}
    assert await _servers(host) == before


class _Together:
    """The engine for two writers, who both have read before one of them writes."""

    def __init__(self, engine: Any) -> None:
        self._engine, self._read = engine, Barrier(2, timeout=30)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    def compare_and_set_node(self, *args: Any, **more: Any) -> bool:
        self._read.wait()
        return bool(self._engine.compare_and_set_node(*args, **more))


async def _changed_at_once(host: Host) -> list[str]:
    """Two processes make the same change of one record; what each of them hears."""
    engine: Any = _Together(host.engine)

    def change() -> str:
        registry = ServerRegistry(engine, ServerRegistryView(), config=RuntimeConfig())
        try:
            registry.set_desired("files-mcp", "enabled", actor="usr:one")
        except RegistryRefused as refused:
            return refused.code
        return "changed"

    with use_session(host.process):
        both = (asyncio.to_thread(change), asyncio.to_thread(change))
        return sorted(await asyncio.gather(*both))


@pytest.mark.spec("ARBORA-OPS-R009.18")
def test_of_two_writers_of_one_revision_one_is_told_so() -> None:
    async def scenario(stack: dict[str, Any]) -> None:
        host = Host(stack)
        await _prepare(host.runtime, stack["signer_key"])
        await _registry(host)
        assert await _changed_at_once(host) == ["REGISTRATION_CONFLICT", "changed"]

    with _engine_process() as stack:
        asyncio.run(scenario(stack))


def test_only_the_process_writes_the_record_of_a_server() -> None:
    with _engine_process() as stack:
        asyncio.run(_scenario(stack))
