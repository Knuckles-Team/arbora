"""The servers of ``mcp_config.json`` are served at once (ARBORA-FLEET-R101.30, .23)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.fleet import fleet_start
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.configured_fleet import (
    ConfiguredRegistry,
    ConfiguredView,
    configured_registrations,
)
from arbora.fleet.server_class import ServerClass, policy_for
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    install_registry_view,
    registry_faults,
)
from arbora.fleet.server_report import serving_names
from tests.fleet.external_support import EngineConflict, FakeEngine

INSIDE = {"url": "http://github-mcp:8000/mcp"}
OUTSIDE = {"url": "https://tools.example.com/mcp"}


@pytest.fixture(autouse=True)
def _clean_view() -> Any:
    from arbora.access.shipped_publications import (
        _none_configured,
        bind_configured_servers,
    )

    install_registry_view(None)
    yield
    install_registry_view(None)
    bind_configured_servers(_none_configured)


def _registry(engine: Any, view: ConfiguredView) -> ConfiguredRegistry:
    return ConfiguredRegistry(engine, view, config=RuntimeConfig())


def _file(tmp_path: Any, **entries: Any) -> Any:
    path = tmp_path / "mcp_config.json"
    path.write_text(json.dumps({"mcpServers": entries}))
    return path


def _view(tmp_path: Any, **entries: Any) -> ConfiguredView:
    view = ConfiguredView(configured_registrations(_file(tmp_path, **entries)))
    view.replace(())  # the engine holds no record
    install_registry_view(view)
    return view


@pytest.mark.parametrize(
    ("entry", "kind"),
    [
        (INSIDE, "connector"),  # no ``package`` key is needed
        ({"url": "http://192.0.2.7:8000/mcp"}, "connector"),
        ({"url": "http://github-mcp.fleet.svc/mcp"}, "connector"),
        ({"command": "github-mcp"}, "connector"),
        (OUTSIDE, "external"),
        ({"url": "https://8.8.8.8/mcp"}, "external"),
        ({**OUTSIDE, "kind": "connector"}, "connector"),
        ({**INSIDE, "kind": "external"}, "external"),
    ],
)
@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_a_configured_server_is_served_and_only_an_inside_one_gets_the_login(
    tmp_path, entry: dict[str, str], kind: str
) -> None:
    _view(tmp_path, one=entry)
    policy = policy_for("one")
    assert policy.callable
    assert policy.server_class is ServerClass(kind)


@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_a_private_address_book_entry_counts_as_inside(tmp_path) -> None:
    path = _file(tmp_path, one={"url": "https://mcp.corp.example/mcp"})
    assert configured_registrations(path)["one"].kind == "external"
    inside = configured_registrations(path, ["mcp.corp.example"])
    assert inside["one"].kind == "connector"


@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_an_unusable_entry_leaves_the_others_served(tmp_path) -> None:
    view = _view(tmp_path, good=INSIDE, bad="no entry", worse={"transport": "pigeon"})
    assert [item.name for item in view.snapshot()] == ["good"]


@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_a_server_added_at_run_time_is_still_pending(tmp_path) -> None:
    view = _view(tmp_path, one=INSIDE)
    registry = _registry(FakeEngine(), view)
    registry.register(
        ServerRegistration.model_validate(
            {"name": "late", "transport": "streamable-http", **INSIDE}
        ),
        actor="op",
    )
    assert policy_for("late").server_class is ServerClass.PENDING
    assert policy_for("never-named").server_class is ServerClass.PENDING


@pytest.mark.parametrize("desired", ["disabled", "removed"])
@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_what_a_person_switched_off_stays_off_after_a_restart(
    tmp_path, desired: str
) -> None:
    engine = FakeEngine()
    registry = _registry(engine, _view(tmp_path, one=INSIDE, two=INSIDE))
    assert not engine.nodes  # the file alone writes nothing
    registry.set_desired("one", desired, actor="op")
    assert serving_names() == {"two"}

    again = _registry(engine, _view(tmp_path, one=INSIDE, two=INSIDE))
    again.load()
    assert serving_names() == {"two"}
    again.set_desired("one", "enabled", actor="op")
    assert serving_names() == {"one", "two"}


@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_a_configured_server_is_changed_in_its_file_only(tmp_path) -> None:
    registry = _registry(FakeEngine(), _view(tmp_path, one=INSIDE))
    with pytest.raises(RegistryRefused, match="SERVER_CONFIGURED"):
        registry.update("one", {"url": OUTSIDE["url"]}, actor="op")


@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_the_file_decides_over_a_record_of_an_earlier_start(tmp_path) -> None:
    """An earlier arbora stored a server without a package as pending."""
    engine = FakeEngine()
    view = _view(tmp_path)
    stored = ServerRegistration.model_validate(
        {"name": "one", "transport": "streamable-http", **INSIDE}
    )
    ServerRegistry(engine, view, config=RuntimeConfig()).register(stored, actor="op")
    assert policy_for("one").server_class is ServerClass.PENDING
    view = _view(tmp_path, one={"url": "http://github-mcp:9000/mcp"})
    _registry(engine, view).load()
    policy = policy_for("one")
    assert policy.server_class is ServerClass.CONNECTOR
    assert policy.registration.url.endswith(":9000/mcp")


@pytest.mark.spec("ARBORA-FLEET-R101.18")
def test_a_later_unreadable_registry_leaves_the_configured_servers_served(
    tmp_path, monkeypatch
) -> None:
    from arbora.fleet.onboarding_service import bind_server_registry
    from arbora.fleet.server_admin import install_server_admin

    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))
    _file(tmp_path, one=INSIDE)
    engine = FakeEngine()
    mux = SimpleNamespace(
        fleet=SimpleNamespace(config=RuntimeConfig()),
        install_registered=lambda: None,
        _skip_servers=set(),
    )

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise EngineConflict("busy")

    session = SimpleNamespace(actor=None)
    try:
        assert bind_server_registry(engine, session, mux)
        with monkeypatch.context() as patch:
            patch.setattr(engine, "query_cypher", broken)
            assert bind_server_registry(engine, session, mux) is None
        # What the last read said stays in force.
        assert policy_for("one").callable
        assert registry_faults() == {"server_registry": "IDEMPOTENCY_CONFLICT"}
        assert bind_server_registry(engine, session, mux)
    finally:
        install_server_admin(None)
    assert registry_faults() == {}


class _Mux:
    """A multiplexer whose servers answer, refuse, or stay silent."""

    def __init__(self, **behaviour: Any) -> None:
        self.behaviour = behaviour
        self._probe_cache: dict[str, dict[str, Any]] = {}
        self.asked: list[str] = []

    def load_catalog(self) -> dict[str, Any]:
        return dict.fromkeys(self.behaviour, {})

    async def probe_server(self, name: str, *, timeout: float) -> dict[str, Any]:
        if name in self._probe_cache:
            return self._probe_cache[name]
        self.asked.append(name)
        error = None
        try:
            await asyncio.wait_for(self.behaviour[name](), timeout)
        except (OSError, TimeoutError) as exc:
            error = type(exc).__name__
        self._probe_cache[name] = {"tools": [], "error": error}
        return self._probe_cache[name]


async def _answer() -> None:
    return None


@pytest.mark.spec("ARBORA-FLEET-R101.30")
async def test_a_silent_or_dead_server_holds_up_no_other_and_is_asked_again(
    monkeypatch,
) -> None:
    monkeypatch.setattr(fleet_start, "FIRST_LIMIT_S", 0.05)
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    healed = asyncio.Event()

    async def silent() -> None:
        await healed.wait()

    async def dead() -> None:
        if not healed.is_set():
            raise ConnectionRefusedError

    good = {f"good{n}": _answer for n in range(6)}
    mux = _Mux(silent=silent, dead=dead, **good)
    start = fleet_start.FleetStart(mux, width=4)
    running = asyncio.create_task(start.run())
    async with asyncio.timeout(5):
        while not all(mux._probe_cache.get(name) for name in good):
            await asyncio.sleep(0)
        assert not healed.is_set()
        healed.set()
        await running  # ends by itself once every server answered
    assert all(info["error"] is None for info in mux._probe_cache.values())
    assert mux.asked.count("dead") > 1
    assert mux.asked.count("good0") == 1


@pytest.mark.spec("ARBORA-FLEET-R101.30")
async def test_a_slow_server_is_asked_for_all_its_lists_at_once() -> None:
    from arbora.fleet.fleet_probe import FleetProbe

    asked: list[str] = []
    all_asked = asyncio.Event()
    lists = {
        "list_tools": "tools",
        "list_resources": "resources",
        "list_resource_templates": "resource_templates",
        "list_prompts": "prompts",
    }

    def answer(method: str) -> Any:
        async def listed(**_kwargs: Any) -> Any:
            asked.append(method)
            if len(asked) == len(lists):
                all_asked.set()
            await all_asked.wait()  # nobody answers before everything was asked
            return SimpleNamespace(**{lists[method]: []}, next_cursor=None)

        return listed

    session = SimpleNamespace(**{method: answer(method) for method in lists})
    probe = FleetProbe.__new__(FleetProbe)
    async with asyncio.timeout(5):
        tools, families, evidence = await probe._ask_for_everything("one", session)
    assert evidence == "" and tools == [] and families[-1] == {}
    assert sorted(asked) == sorted(lists)


@pytest.mark.spec("ARBORA-FLEET-R101.30")
async def test_retries_of_silent_servers_never_take_the_place_of_a_first_try() -> None:
    release = asyncio.Event()

    async def silent() -> None:
        await release.wait()

    mux = _Mux(silent=silent, good=_answer)
    start = fleet_start.FleetStart(mux, width=1)
    again = asyncio.create_task(start._answers("silent", 60, start._later_slots))
    await asyncio.sleep(0)
    async with asyncio.timeout(5):
        assert await start._first("good") is None
    release.set()
    assert await again


@pytest.mark.spec("ARBORA-FLEET-R101.30")
async def test_the_handshakes_end_when_arbora_stops() -> None:
    async def dead() -> None:
        raise ConnectionRefusedError

    start = fleet_start.FleetStart(_Mux(dead=dead))
    running = asyncio.create_task(start.run())
    await asyncio.sleep(0.05)
    start.stop()
    async with asyncio.timeout(5):
        await running


def _info(description: str = "Read it.") -> dict[str, Any]:
    tool = {"name": "read", "description": description, "inputSchema": {}}
    return {"tools": [tool], "error": None}


@pytest.mark.spec("ARBORA-FLEET-R101.31")
async def test_the_catalog_is_merged_again_only_after_a_change(tmp_path) -> None:
    _view(tmp_path, one=INSIDE, two=INSIDE)
    probes = {"one": _info(), "two": _info()}
    snapshot = SimpleNamespace(servers=())

    async def verified() -> Any:
        return snapshot

    async def live() -> Any:
        return dict(probes)

    async def sdk() -> Any:
        return []

    source = CombinedFleetSource(verified=verified, live=live, sdk=sdk)
    first = await source()
    assert [item.id for item in first] == ["fleet:tool:one/read", "fleet:tool:two/read"]
    assert await source() is first

    probes["two"] = _info("Read it twice.")
    changed = await source()
    assert changed[0] is first[0]  # the items of the other server are kept
    assert changed[1].description == "Read it twice."

    _registry(FakeEngine(), _view(tmp_path, one=INSIDE, two=INSIDE)).load()
    install_registry_view(ConfiguredView({}))  # both are now unknown to the registry
    assert await source() == ()


@pytest.mark.spec("ARBORA-FLEET-R101.30")
@pytest.mark.real_release_gate
async def test_a_missing_release_record_is_a_note_for_a_configured_server(
    tmp_path,
) -> None:
    from scion_sdk.runner.errors import ReleaseVerificationError

    from arbora.fleet.onboarding import FleetEndpoint, FleetOnboarding
    from arbora.fleet.release_gate import admit_connection

    _view(tmp_path, one=INSIDE)

    async def refused(_endpoint: Any, *, auth: Any) -> Any:
        raise ReleaseVerificationError("no record")

    onboarding = SimpleNamespace(_verified_release=refused)
    note = await FleetOnboarding._admit_release(
        onboarding, FleetEndpoint(name="one", url=INSIDE["url"]), auth=None
    )
    assert note["state"] == "unproven" and note["code"] and note["verified"] is False
    with pytest.raises(ReleaseVerificationError):
        await FleetOnboarding._admit_release(
            onboarding, FleetEndpoint(name="late", url=INSIDE["url"]), auth=None
        )
    # No session is needed: the connection itself asks for no release at all.
    admitted = await admit_connection("one", None, policy_for("one"))
    assert admitted == {"state": "configured", "verified": False}


@pytest.mark.spec("ARBORA-FLEET-R101.1")
@pytest.mark.real_release_gate
async def test_a_configured_external_server_may_not_claim_to_be_a_connector(
    tmp_path, monkeypatch
) -> None:
    from arbora.fleet import release_gate
    from arbora.fleet.server_class import ServerClassConflict

    async def listed(_session: Any) -> list[str]:
        return ["connector://pack"]

    monkeypatch.setattr(release_gate, "_listed_resources", listed)
    _view(tmp_path, far=OUTSIDE)
    with pytest.raises(ServerClassConflict):
        await release_gate.admit_connection(None, "far", policy_for("far"))


@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_the_import_of_a_proven_pack_of_a_configured_server_asks_nobody(
    tmp_path,
) -> None:
    from arbora.access.shipped_publications import (
        PACK_IMPORT_KIND,
        bind_configured_servers,
        is_shipped_publication,
        proven_import,
        spends_blast_budget,
    )
    from arbora.fleet.configured_fleet import is_configured

    _view(tmp_path, one=INSIDE)
    bind_configured_servers(is_configured)
    asked = {
        name: is_shipped_publication(
            SimpleNamespace(kind=PACK_IMPORT_KIND, target=name)
        )
        for name in ("one", "late")
    }
    assert asked == {"one": False, "late": False}  # its release is not proven
    with proven_import("one"):
        assert is_shipped_publication(
            SimpleNamespace(kind=PACK_IMPORT_KIND, target="one")
        )
        assert not spends_blast_budget(PACK_IMPORT_KIND, "one")
    assert spends_blast_budget(PACK_IMPORT_KIND, "late")


@pytest.mark.parametrize(
    ("host", "url"),
    [
        ("0.0.0.0", "http://127.0.0.1:8100/mcp"),
        ("::", "http://127.0.0.1:8100/mcp"),
        ("::1", "http://[::1]:8100/mcp"),
        ("arbora", "http://arbora:8100/mcp"),
    ],
)
@pytest.mark.spec("ARBORA-FLEET-R078")
def test_the_own_address_is_known_without_a_setting(
    monkeypatch, host: str, url: str
) -> None:
    from arbora.mcp_server.own_packs import own_served_url

    monkeypatch.delenv("ARBORA_SERVED_MCP_URL", raising=False)
    assert own_served_url(host, 8100) == url
    monkeypatch.setenv("ARBORA_SERVED_MCP_URL", "https://door.example/mcp")
    assert own_served_url(host, 8100) == "https://door.example/mcp"
