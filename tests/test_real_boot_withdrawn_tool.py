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
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import httpx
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
from tests._boot_counted_connector import PAGE
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
    restore_operators,
)
from tests.fleet.external_support import mcp_app, serve
from tests.test_real_boot import (
    AUDIENCE,
    CONNECTOR,
    FIXTURES,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    _free_port,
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
            pack = await capture_server_pack(
                FleetEndpoint(CONNECTOR, f"{url}/mcp", ("127.0.0.1",))
            )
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

    async def retire(self, *uris: str) -> None:
        """Withdraw these parts for good; the head of the pack stays."""
        from medulla.generated.connector_pack import (
            ConnectorPackOpRetire,
            ConnectorPackRetireRequest,
            PackUriPage,
        )

        page = PackUriPage(
            position=0, previous_page_digest="0" * 64, entries=sorted(uris)
        )
        request = ConnectorPackRetireRequest(
            connector=CONNECTOR,
            context=self._context("connector-pack:retire"),
            uri_pages=[page],
        )
        op = ConnectorPackOpRetire(op="retire", request=request)
        params = {"op": op.model_dump(mode="json", exclude_none=True)}
        async with self._runtime.as_principal(PROCESS_SUBJECT, *ROLES) as client:
            await client._send("ConnectorPack", params, TENANT_GRAPH)


def _own_key() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


class Person:
    """A person who calls the connector, and the connector's own count of the calls."""

    def __init__(self, door: Door, url: str) -> None:
        self._door, self._url = door, url

    def call(self, tool: str) -> str:
        """What the call of a tool answers: its result, or the refusal with its reason."""
        return self.call_with(tool, _own_key())

    def call_with(self, tool: str, headers: Mapping[str, str]) -> str:
        params = {"server": CONNECTOR, "tool": tool, "arguments": {}}
        return self.use("fleet.call", params, headers)

    def read(self) -> str:
        return self.use("fleet.resources.read", {"server": CONNECTOR, "uri": PAGE})

    def prompt(self) -> str:
        return self.use("fleet.prompts.get", {"server": CONNECTOR, "name": "hello"})

    def use(
        self, op: str, params: dict[str, Any], once: Mapping[str, str] | None = None
    ) -> str:
        return _told(self._settled(op, params, once or {}))

    def _settled(
        self, op: str, params: dict[str, Any], headers: Mapping[str, str]
    ) -> Any:
        """The answer; a caller who is told to try again in a moment does so."""
        until = time.monotonic() + SETTLES_S
        response = self._door.post(op, params, **headers)
        while _come_again(response, until):
            headers = {name: uuid.uuid4().hex for name in headers}
            response = self._door.post(op, params, **headers)
        return response

    def reached(self, tool: str) -> int:
        async def ask() -> Any:
            async with Client(self._url) as client:
                return await client.call_tool("asked", {})

        answer = asyncio.run(ask()).content[0].text
        return int(json.loads(answer).get(tool, 0))


#: How long arbora may take to read a connector again after a start or an import.
SETTLES_S = 30.0
#: The refusals that tell the caller to send the same call again. Nothing has run.
_IN_A_MOMENT = (
    "connector_is_being_read",
    "release_is_being_checked",
    "changed_while_it_was_checked",
    "changed_since_it_was_admitted",
)


def _come_again(response: Any, until: float) -> bool:
    """Whether the caller was told to come again; it waits a moment first."""
    details = response.json().get("error", {}).get("details", {})
    if details.get("reason") not in _IN_A_MOMENT or time.monotonic() > until:
        return False
    time.sleep(0.2)
    return True


def _told(response: Any) -> str:
    if response.status_code == 200:
        return str(response.json()["result"])
    error = response.json()["error"]
    said = error.get("details", {})
    reason = str(said.get("reason", "")).replace("_", " ")
    told = f"{error['code']}: {reason}. {said.get('next_step', '')}"
    return f"{told}{said.get('detail', '')}"


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def people(value: dict[str, Any]) -> None:
        held.update(value)
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))
        asyncio.run(restore_operators(Runtime(value)))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (COUNTED, *FIXTURES[1:]))
        with _booted_stack(
            before_serve=people,
            signer_grants=(f"tenant:{TENANT}",),
        ) as served:
            yield held | served


def _door(stack: dict[str, Any], person: str, *more: str) -> Door:
    roles = (*PERSON_ROLES, *more)
    return Door(stack, lambda: stack["issuer"].token(person, roles=roles))


def _person(stack: dict[str, Any]) -> Person:
    fleet = json.loads((stack["config_dir"] / "mcp_config.json").read_text())
    return Person(_door(stack, AGENT), fleet["mcpServers"][CONNECTOR]["url"])


@pytest.fixture(scope="module")
def booted(stack: dict[str, Any]) -> tuple[Person, Engine]:
    return _person(stack), Engine(stack)


@pytest.fixture(scope="module")
def second(stack: dict[str, Any]) -> Iterator[Person]:
    """A second arbora process over the same engine, with a memory of its own."""
    port = _free_port()
    env = stack["env"] | {
        name: f"{path}-second"
        for name, path in stack["env"].items()
        if name.startswith("XDG_")
    }
    command = [str(Path(sys.executable).with_name("arbora"))]
    settings = {
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": str(port),
        "auth-type": "jwt",
        "token-jwks-uri": stack["issuer"].jwks_uri,
        "token-issuer": stack["issuer"].name,
        "token-audience": AUDIENCE,
    }
    for name, value in settings.items():
        command += [f"--{name}", value]
    log = stack["root"] / "second.log"
    base_url = f"http://127.0.0.1:{port}"

    def serves() -> bool:
        with contextlib.suppress(httpx.HTTPError):
            return httpx.get(f"{base_url}/health/ready", timeout=5).status_code == 200
        return False

    with log.open("wb") as out:
        process = subprocess.Popen(command, env=env, stdout=out, stderr=out)
    try:
        test_real_boot._wait(
            serves,
            timeout=test_real_boot.BOOT_TIMEOUT_S,
            what="the second arbora",
            logs=lambda: log.read_text(errors="replace")[-8000:],
        )
        yield _person(stack | {"base_url": base_url})
    finally:
        test_real_boot._terminate(process)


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
    assert "the engine no longer holds it" in refused
    assert "three:2" in person.call("three")


@pytest.mark.spec("ARBORA-FLEET-R101.41")
def test_a_retired_tool_is_refused_at_once(booted: tuple[Person, Engine]) -> None:
    person, engine = booted
    asyncio.run(engine.retire(f"tool://{CONNECTOR}/three"))
    refused = person.call("three")
    assert person.reached("three") == 2, refused
    assert "the engine no longer holds it" in refused


@pytest.mark.spec("ARBORA-FLEET-R101.41")
@pytest.mark.parametrize("headers", [_own_key, dict], ids=["with a key", "without"])
def test_what_a_call_takes(
    booted: tuple[Person, Engine], record_property: Any, headers: Any
) -> None:
    person, _engine = booted
    took = []
    for _ in range(100):
        began = time.perf_counter()
        assert "four:" in person.call_with("four", headers())
        took.append((time.perf_counter() - began) * 1000)
    cuts = statistics.quantiles(took, n=100)
    print(
        f"fleet.call, key {bool(headers())}: p50 {cuts[49]:.1f} ms, p99 {cuts[98]:.1f} ms"
    )
    record_property("fleet_call_p50_ms", round(cuts[49], 1))


@pytest.mark.spec("ARBORA-FLEET-R101.41")
def test_a_retired_prompt_and_resource_are_refused_at_once(
    booted: tuple[Person, Engine],
) -> None:
    person, engine = booted
    assert "hello:1" in person.prompt() and "page:" in person.read()
    pages = person.reached("page")  # an import reads it too
    asyncio.run(engine.retire(f"prompt://{CONNECTOR}/hello", PAGE))
    refused = person.prompt(), person.read()
    assert all("the engine no longer holds it" in answer for answer in refused), refused
    assert (person.reached("hello"), person.reached("page")) == (1, pages)


@pytest.mark.spec("ARBORA-FLEET-R101.42")
def test_a_connector_switched_off_in_one_process_is_refused_in_the_other(
    stack: dict[str, Any], second: Person
) -> None:
    operator = _door(stack, OWNER, "fleet:control")

    def switch(action: str) -> None:
        op, name = f"fleet.server.{action}", {"name": CONNECTOR}
        once = {"Idempotency-Key": uuid.uuid4().hex}
        asked = operator.post(op, name, **once)
        assert asked.status_code == 428, asked.text
        plan = {"Arbora-Plan-Ref": asked.json()["error"]["details"]["plan_ref"]}
        operator.answer(op, name, **once, **plan)

    assert "five:1" in second.call("five")
    switch("disable")
    refused = second.call("five")
    assert second.reached("five") == 1, refused
    assert "switched the connector off" in refused
    switch("enable")
    # Its new handshake runs beside the first calls; until then nobody is asked.
    test_real_boot._wait(
        lambda: "five:2" in second.call("five"),
        timeout=30,
        what="the connector in the other process",
        logs=lambda: second.call("five"),
    )
