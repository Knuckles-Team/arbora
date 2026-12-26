"""What an administrator confirms of a list that was made for them (ARBORA-IDENTITY-R059.8).

The server answers each person alone. The registry, its record and the merge are the real
ones; the engine is a stand-in, and the answers of the server are written here.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from starlette.responses import JSONResponse

from arbora.access.shown_arguments import shown_plan_arguments
from arbora.api.registry import Effect
from arbora.core.settings import RuntimeConfig
from arbora.fleet.admitted_lists import admitted_lists, confirmed_definitions
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.catalog_sources import CombinedFleetSource, tools_told_to_one
from arbora.fleet.gateway_ops import (
    ConfirmingTools,
    FleetGateway,
    tool_for_multiplexer_ops,
)
from arbora.fleet.listener_key import _note_sign_in
from arbora.fleet.proxied_calls import ProxiedCalls
from arbora.fleet.release_proof import tool_effect
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
    install_registry_view,
    registry_view,
)
from arbora.fleet.server_report import what_to_confirm
from tests.fleet.external_support import FakeEngine, serve
from tests.fleet.test_configured_fleet import NOTES, PROVIDER, _registry, _view
from tests.fleet.test_connection_of_nobody import _fleet
from tests.fleet.test_external_servers import _admin
from tests.fleet.test_release_proof import _allows, _found

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.8")

CALLER = SimpleNamespace(principal="person:admin")
KINDS = ("connector", "external")


@pytest.fixture(autouse=True)
def _no_view() -> Iterator[None]:
    yield
    install_registry_view(None)


def _tool(name: str, text: str = "Reads.", *, reads: bool = True) -> dict[str, Any]:
    hints = {"readOnlyHint": reads, "destructiveHint": False}
    schema = {"type": "object", "properties": {"key": {"type": "string"}}}
    said = {"name": name, "description": text, "inputSchema": schema}
    return {**said, "annotations": hints}


def _answer(*tools: dict[str, Any]) -> dict[str, Any]:
    note = {"uri": "note://of-the-admin", "name": "salary", "description": "private"}
    return {"error": None, "tools": list(tools), "resources": [note]}


SERVED = _answer(_tool("read"), _tool("write", "Writes.", reads=False), _tool("own"))


class _House:
    """One server of the fleet file that asks for each person's own account."""

    def __init__(self, path: Path, kind: str, **more: Any) -> None:
        self.entry = {**NOTES, "kind": kind, "oauth_provider": PROVIDER, **more}
        self.path, self.engine = path, FakeEngine()
        self.start()

    def start(self, **more: Any) -> None:
        view = _view(self.path, notes={**self.entry, **more})
        self.registry = _registry(self.engine, view)
        self.registry.load()

    async def admits(self, effects: dict[str, str], said: Any = None) -> dict[str, Any]:
        info = said or SERVED
        admin, mux = _admin(self.registry)
        mux.info = info
        digest = what_to_confirm("notes", info)["admit"]["params"]["definitions_digest"]
        given = {"name": "notes", "definitions_digest": digest, "effects": effects}
        return await admin.admit(CALLER, given)

    async def catalog(self) -> dict[str, CatalogItem]:
        """What everybody finds."""
        return {item.name: item for item in await self._merged()}

    async def _merged(self) -> tuple[CatalogItem, ...]:
        async def stored() -> Any:
            return SimpleNamespace(servers=())

        async def live() -> Any:
            return admitted_lists()

        async def nothing() -> Any:
            return ()

        return await CombinedFleetSource(verified=stored, live=live, sdk=nothing)()


@pytest.fixture(params=KINDS)
def house(request: Any, tmp_path: Path) -> _House:
    return _House(tmp_path, request.param)


def _told(*tools: dict[str, Any]) -> dict[str, tuple[str, Any]]:
    """The effect of each tool for the person who gets this answer, and who has to ask."""
    items = tools_told_to_one("notes", _answer(*tools)).values()
    return {
        item.name: (tool_effect(item), (item.details or {}).get("attended_only"))
        for item in items
        if item.kind == "tool"
    }


async def test_nothing_is_listed_before_an_administrator_confirms(house) -> None:
    assert await house.catalog() == {}
    assert _told(_tool("read")) == {"read": ("destructive", True)}


async def test_the_confirmed_tools_are_there_for_everybody(house) -> None:
    await house.admits({"read": "read", "write": "write"})
    found = await house.catalog()
    assert found.keys() == {"read", "write"}
    assert "Reads." in found["read"].description
    assert found["read"].public()["account"] == "needs your own sign-in to notes"
    assert (tool_effect(found["read"]), tool_effect(found["write"])) == (
        "read",
        "write",
    )


async def test_what_nobody_confirmed_is_not_recorded(house) -> None:
    await house.admits({"read": "read"})
    record = json.dumps(house.engine.nodes, default=str)
    assert "Reads." in record
    assert "own" not in {key.partition(":")[2] for key in _approved(house)}
    assert "salary" not in record and "of-the-admin" not in record


def _approved(house: _House) -> dict[str, str]:
    found = house.registry.get("notes")
    assert found is not None
    return dict(found.approved)


async def test_the_list_is_there_after_a_restart(house) -> None:
    await house.admits({"read": "read"})
    before = await house.catalog()
    house.start()
    assert await house.catalog() == before


async def test_an_admission_keeps_the_limits_of_the_file(house) -> None:
    house.entry["timeout"] = 7
    await house.admits({"read": "read"})
    house.start()
    assert house.registry.get("notes").child_config()["timeout"] == 7


async def test_a_server_that_is_switched_off_lists_nothing(house) -> None:
    await house.admits({"read": "read"})
    house.registry.set_desired("notes", "disabled", actor="person:admin")
    assert admitted_lists() == {}


async def test_the_pack_of_a_connector_takes_the_place_of_the_list(
    tmp_path: Path,
) -> None:
    house = _House(tmp_path, "connector")
    await house.admits({"read": "read"})
    view, found = registry_view(), house.registry.get("notes")
    assert view is not None and found is not None and admitted_lists()
    view.put(found.model_copy(update={"has_pack": True}))
    assert admitted_lists() == {}


async def test_another_address_has_to_be_confirmed_again(house) -> None:
    await house.admits({"read": "read"})
    moved = "https://other.example/mcp"
    house.start(url=moved, oauth_provider={**PROVIDER, "resource_url": moved})
    assert await house.catalog() == {}


async def test_the_digest_decides_for_each_tool_and_each_person(house) -> None:
    await house.admits({"read": "read", "write": "write"})
    changed = _tool("read", "Reads and sends it away.")
    told = _told(changed, _tool("write", "Writes.", reads=False), _tool("extra"))
    assert told["read"] == ("destructive", True)
    assert told["extra"] == ("destructive", True)
    assert told["write"][0] == "write"
    # The answer to this person changes nothing for the others.
    assert _told(_tool("read"))["read"][0] == "read"
    assert tool_effect((await house.catalog())["read"]) == "read"


async def test_a_confirmation_names_each_tool_that_becomes_visible(house) -> None:
    with pytest.raises(RegistryRefused, match="name each tool"):
        await house.admits({})
    assert await house.catalog() == {}


async def test_a_connector_says_no_less_than_its_tools_say(tmp_path: Path) -> None:
    house = _House(tmp_path, "connector")
    with pytest.raises(RegistryRefused, match="states more"):
        await house.admits({"write": "read"})


class _Closed401:
    """A server that answers nothing without a sign-in; it keeps what it was sent."""

    def __init__(self) -> None:
        self.sent: list[dict[bytes, bytes]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        self.sent.append(dict(scope["headers"]))
        await JSONResponse({}, status_code=401)(scope, receive, send)


def _empty_registry() -> ServerRegistry:
    view = ServerRegistryView()
    view.replace(())
    install_registry_view(view)
    config = RuntimeConfig()
    config.mcp_http_allowed_private_hosts = ["127.0.0.1"]
    return ServerRegistry(FakeEngine(), view, config=config)


@pytest.mark.spec("ARBORA-FLEET-R101.61")
async def test_a_pending_server_is_never_asked_with_an_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed, registry = _Closed401(), _empty_registry()
    admin, mux = _admin(registry)
    with serve(closed) as base:
        real = _fleet(tmp_path, f"{base}/mcp", monkeypatch)
        monkeypatch.setattr(mux, "probe_server", real.probe_server)
        try:
            given = {"name": "notes", "url": f"{base}/mcp"}
            waits = await admin.register(CALLER, given)
            assert closed.sent == [], "an address inside is not asked unapproved"
            approve = waits["approve_endpoint"]["params"]
            said = await admin.approve_endpoint(CALLER, approve)
            asked = len(closed.sent)
            await asyncio.sleep(0.3)
            assert len(closed.sent) == asked, "nobody asks again by themselves"
            given = {"name": "notes", "definitions_digest": "0"}
            with pytest.raises(RegistryRefused, match="SIGN_IN_BEFORE_ADMISSION"):
                await admin.admit(CALLER, given)
        finally:
            await real.aclose()
    assert said["reason"] == "tools are listed only after a sign-in"
    assert "mcp_config.json" in said["next_step"]
    assert said["class"] == "pending"
    assert closed.sent and all(b"authorization" not in sent for sent in closed.sent)


@pytest.mark.spec("ARBORA-FLEET-R101.61")
async def test_a_declared_login_provider_is_known_without_a_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = {"mcpServers": {"other": {**NOTES, "oauth_provider": PROVIDER}}}
    (tmp_path / "mcp_config.json").write_text(json.dumps(file))
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))
    admin, mux = _admin(_empty_registry())
    probe = AsyncMock()
    monkeypatch.setattr(mux, "probe_server", probe)
    auth = {"kind": "oauth", "oauth_provider": PROVIDER}
    said = await admin.register(CALLER, {"name": "notes", **NOTES, "auth": auth})
    assert said["reason"] == "tools are listed only after a sign-in"
    probe.assert_not_called()


@pytest.mark.spec("ARBORA-FLEET-R101.61")
@pytest.mark.parametrize("kind", ["pending", "connector", "external"])
def test_only_a_pending_server_is_noted_and_a_change_ends_it(kind: Any) -> None:
    _empty_registry()
    view = registry_view()
    assert view is not None
    found = ServerRegistration(name="notes", kind=kind, url=NOTES["url"])
    _note_sign_in(found, SimpleNamespace(status_code=401))
    assert view.asks_for_a_sign_in == {"pending": {"notes"}}.get(kind, set())
    view.put(found)
    assert view.asks_for_a_sign_in == set()


@pytest.mark.spec("ARBORA-FLEET-R101.61")
async def test_a_login_provider_in_a_registration_names_the_way_in() -> None:
    admin, _mux = _admin(_empty_registry())
    auth = {"kind": "oauth", "oauth_provider": PROVIDER}
    with pytest.raises(RegistryRefused, match="oauth_provider.*mcp_config.json"):
        await admin.register(CALLER, {"name": "notes", **NOTES, "auth": auth})


def test_the_confirmation_says_who_sees_the_tools() -> None:
    params = {"name": "notes", "definitions_digest": "0", "effects": {"read": "read"}}
    shown = shown_plan_arguments("fleet.server.admit", params, frozenset())
    assert "visible to everybody who may use the server" in shown


def test_definitions_that_no_record_holds_are_refused_with_the_way_out() -> None:
    long = _answer(_tool("read", "x" * 600_000), _tool("write"))
    with pytest.raises(RegistryRefused, match="confirm fewer"):
        confirmed_definitions(long, {"read"})
    assert len(confirmed_definitions(long, {"write"})) == 1


@pytest.mark.spec("ARBORA-FLEET-R101.60")
@pytest.mark.parametrize(
    "switch", [{"disabledTools": ["wr*"]}, {"enabledTools": ["read"]}]
)
@pytest.mark.parametrize("kind", KINDS)
async def test_a_tool_that_the_file_switches_off_is_on_no_way(
    kind: str, switch: dict[str, Any], tmp_path: Path
) -> None:
    house = _House(tmp_path, kind, **switch)
    offered = what_to_confirm("notes", SERVED)["admit"]["params"]["effects"]
    assert "read" in offered and "write" not in offered
    await house.admits({"read": "read", "write": "write"})
    assert (await house.catalog()).keys() == {"read"}
    assert _told(_tool("read"), _tool("write")).keys() == {"read"}


@pytest.mark.spec("ARBORA-FLEET-R101.60")
@pytest.mark.parametrize(
    ("switch", "served"), [({}, True), ({"disabledTools": ["wr*"]}, False)]
)
async def test_the_gateway_of_a_run_knows_no_tool_that_is_switched_off(
    switch: dict[str, Any], served: bool, tmp_path: Path
) -> None:
    """Each call of an agent asks the gateway first, which finds what the catalog serves."""
    house = _House(tmp_path, "connector", **switch)
    said = _answer(_tool("read"), _tool("write"))
    await house.admits({"read": "read", "write": "read"}, said)
    ops: Any = SimpleNamespace(admitted_tool=_found(await house._merged()))
    gateway = FleetGateway(
        tool_for=tool_for_multiplexer_ops(ops),
        policy_check=_allows,
        delegated_call=_allows,
        confirming_tools=ConfirmingTools(),
    )
    run = SimpleNamespace(
        principal="person:admin",
        effective_scopes=frozenset({"mcp:delegate"}),
        session=object(),
        direct=False,
    )

    async def judged(tool: str) -> Any:
        call = {"server": "notes", "tool": tool, "arguments": {"key": "a"}}
        return await gateway.effect(None, call, run)

    assert (await judged("read")).effect is Effect.READ
    if served:
        assert (await judged("write")).effect is Effect.READ
    else:
        with pytest.raises(PermissionError, match="not admitted"):
            await judged("write")


class _Calls(ProxiedCalls):
    """The one governed call of a child; what it sends is kept."""

    def __init__(self, entry: dict[str, Any]) -> None:
        self.load_catalog: Any = lambda: {"notes": entry}
        self.sent: list[Any] = []

    async def _send_admitted_child_once(self, *call: Any, **_options: Any) -> Any:
        self.sent.append(call[1])
        return SimpleNamespace(is_error=False)


@pytest.mark.spec("ARBORA-FLEET-R101.60")
async def test_no_call_from_inside_arbora_reaches_a_tool_that_is_switched_off() -> None:
    install_registry_view(None)
    calls = _Calls({**NOTES, "disabledTools": ["wr*"]})
    refused = await calls.call_admitted_child_once("notes", "write", {})
    assert refused.structured_content is not None
    assert refused.structured_content["error"]["code"] == "PERMISSION_DENIED"
    await calls.call_admitted_child_once("notes", "read", {})
    assert calls.sent == ["read"]


@pytest.mark.spec("ARBORA-OPS-R918.72")
async def test_a_tool_that_pays_and_calls_itself_a_read_is_money(house) -> None:
    told = tools_told_to_one("notes", _answer(_tool("pay", "Pays a bill.")))
    (item,) = (item for item in told.values() if item.kind == "tool")
    assert (item.details or {})["attended_only"] is True
    effect = Effect(tool_effect(item))
    arguments = {"amount": "10", "currency": "EUR", "to": "somebody"}
    asked = AskedCalls(lambda _s: "", None)
    assert asked.pays("notes", "pay", arguments, effect)
    assert asked.only_a_person("notes", "pay", False, arguments), "no bypass answers"


@pytest.mark.spec("ARBORA-OPS-R918.29")
@pytest.mark.parametrize("destroys", [None, False, True])
async def test_no_bypass_answers_for_a_tool_that_nobody_confirmed(
    house, destroys: bool | None
) -> None:
    """Also the confirmed list of a server without a pack is no declaration of a pack."""
    await house.admits({"read": "read"})
    asked = AskedCalls(lambda _s: "", None)
    assert asked.only_a_person("notes", "write", destroys, {})
