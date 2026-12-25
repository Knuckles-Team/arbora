"""The key a connector asks of every caller goes to that connector alone (R101.48)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from scion_sdk.mcp.listener_key import LISTENER_KEY_HEADER, LISTENER_KEY_REFUSED
from scion_sdk.mcp.network import NetworkServingConfig

from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
from arbora.core.settings import RuntimeConfig, mcp_config_path
from arbora.deployment import production_ops
from arbora.fleet import fleet_start
from arbora.fleet.admission import Admission, admission
from arbora.fleet.child_machines import ChildState
from arbora.fleet.child_resilience import ChildRuntime
from arbora.fleet.client_toolsets import open_tool_client
from arbora.fleet.configured_fleet import configured_registrations
from arbora.fleet.listener_key import (
    KEY_UNAVAILABLE,
    ListenerKeyRefused,
    key_refused,
)
from arbora.fleet.onboarding_capture import (
    _child_auth,
    configured_fleet_endpoints,
    open_release_session,
)
from arbora.fleet.release_proof import fleet_faults, known_facts
from arbora.fleet.server_registry import registry_view
from arbora.fleet_tool_call import FleetToolCallError, call_fleet_tool
from arbora.security.actor_context import ActorContext
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import SpyApp, declare, mcp_app, serve, tool_server

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.48")

KEY = "k" * 40
HEADER = LISTENER_KEY_HEADER.lower()
REF = "env://GUARDED_LISTENER"


def _with_boundary(app: Any) -> Any:
    """The app as the connector library serves it with a listener key."""
    boundary = NetworkServingConfig(
        transport="streamable-http",
        host="127.0.0.1",
        port=0,
        auth_type="none",
        allowed_hosts=(),
        listener_key=hashlib.sha256(KEY.encode()).digest(),
    )
    for layer in reversed(boundary.fastmcp_run_kwargs()["middleware"]):
        app = layer.cls(app, *layer.args, **layer.kwargs)
    return app


@pytest.fixture
def door() -> Iterator[tuple[str, SpyApp]]:
    """A connector behind the listener boundary of the connector library."""
    app = SpyApp(_with_boundary(mcp_app(tool_server())))
    with _served(app) as url:
        yield url, app


@pytest.fixture
def other() -> Iterator[tuple[str, SpyApp]]:
    app = mcp_app(tool_server("other"))
    with _served(app) as url:
        yield url, app


@contextmanager
def _served(app: Any) -> Iterator[str]:
    with serve(app) as base:
        yield f"{base}/mcp"


def _entry(url: str, **more: Any) -> dict[str, Any]:
    return {
        "url": url,
        "kind": "external",
        "allowed_private_hosts": ["127.0.0.1"],
        **more,
    }


@pytest.fixture
def fleet(
    registry: Any,
    door: tuple[str, SpyApp],
    other: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Any:
    """Two configured servers over the real multiplexer; only one names a key."""
    monkeypatch.setenv("GUARDED_LISTENER", KEY)
    declare(
        {"guarded": _entry(door[0], listener_key_ref=REF), "free": _entry(other[0])}
    )
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    view = registry_view()
    assert view is not None
    for item in configured_registrations(mcp_config_path()).values():
        view.put(item.model_copy(update={"effects": {"echo": "read", "other": "read"}}))
        asyncio.run(mux.apply_registration(item.name, item.child_config()))
    return mux


def _sent(app: SpyApp) -> set[str | None]:
    return {request.get(HEADER) for request in app.requests}


async def _call(server: str = "guarded", tool: str = "echo") -> Any:
    return await call_fleet_tool(
        read_only=False,
        tool=tool,
        server=server,
        params={"text": "hi"},
        params_style="kwargs",
        actor=SimpleNamespace(principal="operator"),
        config=RuntimeConfig(),
    )


async def test_each_way_to_the_server_carries_its_key_and_no_other_server_gets_it(
    fleet: Any, door: tuple[str, SpyApp], other: tuple[str, SpyApp]
) -> None:
    async def probe() -> None:
        info = await fleet.probe_server("guarded", force=True)
        assert not info.get("error"), info

    async def call() -> None:
        assert "echo:hi" in str(await _call())

    async def pack() -> None:
        (endpoint,) = (e for e in configured_fleet_endpoints() if e.name == "guarded")
        auth = _child_auth(RuntimeConfig())
        async with open_release_session(endpoint, auth=auth) as session:
            assert await session.list_tools()

    for way in (probe, call, pack):
        door[1].requests.clear()
        await way()
        assert door[1].requests and _sent(door[1]) == {KEY}, way.__name__
    assert not (await fleet.probe_server("free", force=True)).get("error")
    assert "echo:hi" in str(await _call("free", "other"))
    assert _sent(other[1]) == {None}


async def test_an_operator_command_opens_the_connector_with_its_key(
    door: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The onboarding command is a process of its own, which holds no registry."""
    monkeypatch.setattr("arbora.fleet.server_registry._installed", None)
    monkeypatch.setattr("arbora.security.service_addresses._rule", None)
    monkeypatch.setenv("GUARDED_LISTENER", KEY)
    declare({"guarded": _entry(door[0], kind="connector", listener_key_ref=REF)})
    opened: list[int] = []

    async def onboard(_onboarding: Any, endpoints: Any, **_: Any) -> Any:
        auth = _child_auth(RuntimeConfig())
        async with open_release_session(endpoints[0], auth=auth) as session:
            opened.append(len(await session.list_tools()))
        return SimpleNamespace(failed={}, as_dict=lambda **_: {})

    monkeypatch.setattr("arbora.fleet.onboarding.onboard_fleet", onboard)
    compute = SimpleNamespace(for_graph=lambda _: SimpleNamespace(async_client=None))
    lease = SimpleNamespace(credential_lease=None)
    held = SimpleNamespace(actor=lease, graph="g", tenant="t")
    host = SimpleNamespace(
        open=lambda: nullcontext((held, SimpleNamespace(graph_compute=compute))),
        action_policies=lambda *_: SimpleNamespace(),
    )
    report = await production_ops._onboard_fleet("", cast(Any, host))
    assert report["ok"] is True
    assert opened and _sent(door[1]) == {KEY}


@pytest.mark.parametrize("by", ["server", "url"])
async def test_the_path_of_a_connector_carries_the_key_too(
    fleet: Any, door: tuple[str, SpyApp], by: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = registry_view()
    assert view is not None
    found = view.get("guarded")
    assert found is not None
    view.put(found.model_copy(update={"kind": "connector"}))
    monkeypatch.setenv("MCP_CONFIG", str(mcp_config_path()))
    server, url = ("guarded", "") if by == "server" else ("", door[0])
    answer = await call_fleet_tool(
        tool="echo",
        actor=ActorContext(
            actor_id="alice", roles=(), tenant_id="t", authenticated=True
        ),
        exchange=lambda _audience: "token",
        config=RuntimeConfig(),
        server=server,
        url=url,
        read_only=False,
        params={"text": "hi"},
        params_style="kwargs",
    )
    assert "echo:hi" in str(answer)
    assert door[1].requests and _sent(door[1]) == {KEY}

    door[1].requests.clear()
    async with open_tool_client(door[0], config=RuntimeConfig()) as client:
        assert client
    assert door[1].requests and _sent(door[1]) == {KEY}


async def test_a_refused_key_is_named_and_asked_no_more_until_a_person_tries_again(
    fleet: Any,
    door: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    wrong = "w" * 40
    monkeypatch.setenv("GUARDED_LISTENER", wrong)
    async with asyncio.timeout(20):
        info = await fleet.probe_server("guarded", force=True)
    assert info.get("error")
    found = admission(known_facts("guarded"))
    assert found.state is Admission.KEY_REFUSED and found.cause == LISTENER_KEY_REFUSED
    assert "guarded" in fleet_faults()["listener_key_refused"]

    before = len(door[1].requests)
    for _ in range(3):
        await fleet.probe_server("guarded", force=True)
        with pytest.raises(
            FleetToolCallError, match="listener key of guarded"
        ) as refused:
            await _call()
        assert wrong not in str(refused.value)
    assert len(door[1].requests) == before

    view = registry_view()
    assert view is not None
    shown = f"{info} {view.snapshot()} {view.listener_keys} {fleet_faults()}"
    assert wrong not in shown + caplog.text

    monkeypatch.setenv("GUARDED_LISTENER", KEY)
    registration = view.get("guarded")
    assert registration is not None
    view.put(registration)  # what an administrator's fleet.server.enable does
    assert admission(known_facts("guarded")).admitted
    assert not (await fleet.probe_server("guarded", force=True)).get("error")


async def test_a_setting_without_a_value_refuses_that_server_and_sends_nothing(
    fleet: Any, door: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GUARDED_LISTENER")
    async with asyncio.timeout(20):
        assert (await fleet.probe_server("guarded", force=True)).get("error")
        assert not (await fleet.probe_server("free", force=True)).get("error")
    assert door[1].requests == []
    assert known_facts("guarded").listener_key == KEY_UNAVAILABLE
    assert not key_refused("guarded")  # the store may only be away: tried again

    monkeypatch.setenv("GUARDED_LISTENER", KEY)
    assert not (await fleet.probe_server("guarded", force=True)).get("error")
    assert admission(known_facts("guarded")).admitted


def test_only_a_reference_in_the_fleet_file_names_a_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    declare(
        {
            "literal": _entry("https://one.example.test/mcp", listener_key_ref=KEY),
            "local": {"command": "run-it", "listener_key_ref": REF},
        }
    )
    with caplog.at_level(logging.WARNING):
        found = configured_registrations(mcp_config_path())
    for item in found.values():
        assert item.listener_key_ref == "" and "listener_key_ref" in item.refused
    assert KEY not in caplog.text + str(found)


async def test_a_running_child_does_not_reconnect_with_a_refused_key() -> None:
    tries = 0

    async def connect(_stack: Any) -> Any:
        nonlocal tries
        tries += 1
        if tries > 1:
            raise ListenerKeyRefused("guarded", LISTENER_KEY_REFUSED)
        return [SimpleNamespace()], []

    runtime = ChildRuntime(
        "guarded",
        connect=connect,
        restart_backoff_base=0.001,
        confirmations=PlanConfirmations(),
        config=RuntimeConfig(),
    )
    await runtime.start()
    runtime.request_restart("the connector was started again")
    async with asyncio.timeout(5):
        while runtime.state is not ChildState.FAILED:
            await asyncio.sleep(0.001)
    assert tries == 2
    await runtime.aclose()


async def test_the_start_asks_a_server_that_refused_the_key_only_once(
    registry: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.001)
    view = registry_view()
    assert view is not None
    asked: list[str] = []
    keys = view.listener_keys

    class Mux:
        _probe_cache: dict[str, Any] = {}

        def load_catalog(self) -> dict[str, Any]:
            return {"guarded": {}}

        async def probe_server(self, name: str, *, timeout: float) -> dict[str, Any]:
            asked.append(name)
            keys[name] = LISTENER_KEY_REFUSED
            return {"error": "refused"}

    async with asyncio.timeout(5):
        await fleet_start.FleetStart(Mux()).run()
    assert asked == ["guarded"]


async def test_a_replaced_key_is_tried_once_by_itself(
    fleet: Any, door: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.001)
    monkeypatch.setattr(fleet_start, "KEY_PAUSE_S", 0.02)
    first, second = "w" * 40, "v" * 40
    monkeypatch.setenv("GUARDED_LISTENER", first)
    start = fleet_start.FleetStart(fleet, remember=lambda: None)
    running = asyncio.create_task(start.run())

    async def asked_with(key: str) -> list[str | None]:
        async with asyncio.timeout(20):
            while key not in _sent(door[1]) or not key_refused("guarded"):
                await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)  # many looks at the setting; the server hears nothing
        return [request.get(HEADER) for request in door[1].requests]

    once = await asked_with(first)
    monkeypatch.setenv("GUARDED_LISTENER", second)
    twice = await asked_with(second)
    assert twice == once + [second] * len(once)

    monkeypatch.setenv("GUARDED_LISTENER", KEY)
    async with asyncio.timeout(20):
        while (
            KEY not in _sent(door[1]) or not admission(known_facts("guarded")).admitted
        ):
            await asyncio.sleep(0.01)
    view = registry_view()
    assert view is not None
    held = str(vars(view))
    assert first not in held and second not in held and KEY not in held
    start.stop()
    await running
