"""What the engine takes away is refused at the next call (ARBORA-FLEET-R101.41).

A served arbora with the default life of its kept catalog. The pack of a connector changes
directly in the engine, past arbora: a tool becomes destructive, a newer pack leaves one
out, a tool is retired. The very next call is judged by what the engine holds then, and the
connector itself says that nothing reached it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import statistics
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastmcp import Client

from arbora.api.contracts.provisioning import opaque_principal
from arbora.fleet.onboarding_capture import FleetEndpoint, capture_server_pack
from arbora.semantic_provisioning import (
    _owner_principal,
    attest_self_served_catalog,
    shell_context,
)
from tests import _boot_counted_connector as counted
from tests import test_real_boot
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.fleet.external_support import mcp_app, serve
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door

__all__ = ["pytestmark"]

COUNTED = ("_boot_counted_connector.py", *FIXTURES[0][1:])


class Engine:
    """The engine of the stack, changed by its operator and not by arbora."""

    def __init__(self, stack: dict[str, Any]) -> None:
        self._runtime = Runtime(stack)

    def _context(self, purpose: str, **bound: Any) -> Any:
        said = {
            "caller_principal": opaque_principal(PROCESS_SUBJECT),
            "actor_scope": opaque_principal(PROCESS_SUBJECT),
            "policy_revision": POLICY_VERSION,
            "purpose_id": purpose,
            **bound,
        }
        shell = shell_context(TENANT, f"withdrawn-tool:{uuid.uuid4().hex}")
        return shell.model_copy(update=said)

    async def publish(self, **tools: Any) -> None:
        """Import a pack of the connector that holds just these tools."""
        from medulla import MedullaClient
        from scion_sdk.sinks.medulla import MedullaSink

        with serve(mcp_app(counted.server(**tools))) as url:
            pack = await capture_server_pack(FleetEndpoint(CONNECTOR, f"{url}/mcp"))
        stack = self._runtime._stack
        async with (
            self._runtime.as_principal(PROCESS_SUBJECT, *ROLES) as client,
            await MedullaClient.connect(
                socket_path=stack["socket_path"],
                auth_secret=stack["secret"],
                graph_name="__commons__",
                verified_context=self._runtime.claims(PROCESS_SUBJECT, ROLES),
            ) as commons,
        ):
            binding = await attest_self_served_catalog(
                client,
                commons,
                tenant_id=TENANT,
                graph=TENANT_GRAPH,
                pack=pack,
                bind_graph=lambda _graph: contextlib.nullcontext(),
            )
            owner = await _owner_principal(
                client, tenant_id=TENANT, graph=TENANT_GRAPH, connector=CONNECTOR
            )

            async def authority(_connector: str) -> Any:
                return binding, self._context("connector-pack:import", principal=owner)

            result = await MedullaSink(client, authority).import_pack(pack)
        assert str(getattr(result, "result", "")) == "imported", result

    async def retire(self, *tools: str) -> None:
        """Withdraw these tools for good; the head of the pack stays."""
        from medulla.generated.connector_pack import (
            ConnectorPackOpRetire,
            ConnectorPackRetireRequest,
        )

        page = {
            "position": 0,
            "previous_page_digest": "0" * 64,
            "entries": [f"tool://{CONNECTOR}/{tool}" for tool in tools],
        }
        request = ConnectorPackRetireRequest(
            connector=CONNECTOR,
            context=self._context("connector-pack:retire"),
            uri_pages=[page],
        )
        op = ConnectorPackOpRetire(op="retire", request=request)
        params = {"op": op.model_dump(mode="json", exclude_none=True)}
        async with self._runtime.as_principal(PROCESS_SUBJECT, *ROLES) as client:
            await client._send("ConnectorPack", params, TENANT_GRAPH)


class Person:
    """A person who calls the connector, and the connector's own count of the calls."""

    def __init__(self, door: Door, url: str) -> None:
        self._door, self._url = door, url

    def call(self, tool: str) -> str:
        """What the call of a tool answers: its result, or the refusal with its reason."""
        params = {"server": CONNECTOR, "tool": tool, "arguments": {}}
        once = {"Idempotency-Key": uuid.uuid4().hex}
        response = self._door.post("fleet.call", params, **once)
        if response.status_code == 200:
            return str(response.json()["result"])
        error = response.json()["error"]
        reason = str(error.get("details", {}).get("reason", ""))
        return f"{error['code']}: {reason.replace('_', ' ')}"

    def reached(self, tool: str) -> int:
        async def ask() -> Any:
            async with Client(self._url) as client:
                return await client.call_tool("asked", {})

        answer = asyncio.run(ask()).content[0].text
        return int(json.loads(answer).get(tool, 0))


@pytest.fixture(scope="module")
def booted() -> Iterator[tuple[Person, Engine]]:
    held: dict[str, Any] = {}

    def people(value: dict[str, Any]) -> None:
        held.update(value)
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (COUNTED, *FIXTURES[1:]))
        with _booted_stack(
            before_serve=people, signer_grants=(f"tenant:{TENANT}",)
        ) as stack:
            fleet = json.loads((held["config_dir"] / "mcp_config.json").read_text())

            def token() -> str:
                return str(held["issuer"].token(AGENT, roles=PERSON_ROLES))

            url = fleet["mcpServers"][CONNECTOR]["url"]
            yield Person(Door(stack, token), url), Engine(stack)


@pytest.mark.spec("ARBORA-FLEET-R101.41")
def test_a_tool_that_a_newer_pack_calls_destructive_asks_at_once(
    booted: tuple[Person, Engine],
) -> None:
    person, engine = booted
    for tool in ("one", "two", "three"):
        assert f"{tool}:1" in person.call(tool)
    asyncio.run(engine.publish(grave=("one",)))
    assert "CONFIRMATION_REQUIRED" in person.call("one")
    assert person.reached("one") == 1


@pytest.mark.spec("ARBORA-FLEET-R101.41")
def test_a_tool_that_a_newer_pack_leaves_out_is_refused_at_once(
    booted: tuple[Person, Engine],
) -> None:
    person, engine = booted
    names = tuple(name for name in counted.NAMES if name != "two")
    asyncio.run(engine.publish(names=names, grave=("one",)))
    refused = person.call("two")
    assert person.reached("two") == 1, refused
    assert "the engine no longer holds the tool" in refused
    assert "three:2" in person.call("three")


@pytest.mark.spec("ARBORA-FLEET-R101.41")
def test_a_retired_tool_is_refused_at_once(booted: tuple[Person, Engine]) -> None:
    person, engine = booted
    asyncio.run(engine.retire("three"))
    refused = person.call("three")
    assert person.reached("three") == 2, refused
    assert "the engine no longer holds the tool" in refused


@pytest.mark.spec("ARBORA-FLEET-R101.41")
def test_what_a_call_takes(booted: tuple[Person, Engine], record_property: Any) -> None:
    person, _engine = booted
    took = []
    for _ in range(100):
        began = time.perf_counter()
        assert "four:" in person.call("four")
        took.append((time.perf_counter() - began) * 1000)
    cuts = statistics.quantiles(took, n=100)
    print(f"fleet.call p50 {cuts[49]:.1f} ms, p99 {cuts[98]:.1f} ms")
    record_property("fleet_call_p50_ms", round(cuts[49], 1))
