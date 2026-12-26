"""The servers of ``mcp_config.json`` are served at once (ARBORA-FLEET-R101.30, .23)."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.fleet import fleet_start, release_proof
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.configured_fleet import (
    ConfiguredRegistry,
    ConfiguredView,
    configured_registrations,
)
from arbora.fleet.handed_packs import HandedPacks
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.server_class import ServerClass, policy_for
from arbora.fleet.server_registry import (
    EVENT_LABEL,
    REGISTRATION_LABEL,
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    fleet_readiness,
    install_registry_view,
    registry_faults,
    removed_servers,
)
from arbora.fleet.server_report import serving_names
from arbora.observability.start_machine import ArboraStart, StartEvent
from tests.fleet._support import serving_start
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
            {"name": "late", "transport": "streamable-http", **OUTSIDE}
        ),
        actor="op",
    )
    assert policy_for("late").server_class is ServerClass.PENDING
    assert policy_for("never-named").server_class is ServerClass.PENDING


@pytest.mark.parametrize("desired", ["disabled", "removed"])
@pytest.mark.spec("ARBORA-FLEET-R101.30")
def test_what_a_person_switched_off_stays_off_after_a_restart(
    tmp_path, desired: Any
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
        {
            "name": "one",
            "transport": "streamable-http",
            "allowed_private_hosts": ("github-mcp",),
            **INSIDE,
        }
    )
    ServerRegistry(engine, view, config=RuntimeConfig()).register(stored, actor="op")
    assert policy_for("one").server_class is ServerClass.PENDING
    view = _view(tmp_path, one={"url": "http://github-mcp:9000/mcp"})
    _registry(engine, view).load()
    policy = policy_for("one")
    assert policy.server_class is ServerClass.CONNECTOR
    assert policy.registration is not None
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
    start = fleet_start.FleetStart(mux, serving_start(), width=4)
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
    probe._fleet = SimpleNamespace(packs=HandedPacks())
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
    start = fleet_start.FleetStart(mux, serving_start(), width=1)
    again = asyncio.create_task(start._answers("silent", 60, start._later_slots))
    await asyncio.sleep(0)
    async with asyncio.timeout(5):
        assert await start._first("good") is None
    release.set()
    assert await again


@pytest.mark.spec("ARBORA-FLEET-R101.30")
@pytest.mark.parametrize("serves", [True, False])
def test_the_handshakes_wait_until_arbora_serves_or_stops(serves: bool) -> None:
    read = threading.Event()
    mux = _Mux(good=_answer)
    arbora = ArboraStart()
    arbora.fire(StartEvent.ENGINE_ANSWERED)

    def read_records() -> bool:
        read.set()
        return True

    start = fleet_start.FleetStart(mux, arbora, read_records=read_records)
    start.start()
    assert read.wait(5)  # the records are read beside the start
    assert mux.asked == []
    if serves:
        arbora.fire(StartEvent.SERVE)
        assert asyncio.run(asyncio.wait_for(start.answers.first("good"), 5))
        start.stop()
    else:
        arbora.stop()
        start.stop()
        asyncio.run(asyncio.wait_for(start.answers.first("good"), 5))
    assert mux.asked == (["good"] if serves else [])


@pytest.mark.spec("ARBORA-FLEET-R101.30")
async def test_the_handshakes_end_when_arbora_stops() -> None:
    async def dead() -> None:
        raise ConnectionRefusedError

    start = fleet_start.FleetStart(_Mux(dead=dead), serving_start())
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


@pytest.mark.spec("ARBORA-FLEET-R101.31")
async def test_a_stored_server_is_read_once_however_often_the_fleet_is_merged(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.fleet import catalog_sources

    _view(tmp_path, one=INSIDE)
    policy = catalog_sources._ServerPolicy(
        required_scopes=frozenset(),
        credential_mode="delegated",
        executor_scopes=frozenset(),
        fleet_effects={},
    )
    read: list[Any] = []

    def reading(server: Any) -> Any:
        read.append(server)
        return "subject", policy, ()

    monkeypatch.setattr(catalog_sources, "_read_server", reading)

    def stored(name: str, body: bytes = b"{}") -> Any:
        return SimpleNamespace(
            registration=object(),
            component=SimpleNamespace(server_name=name),
            content=SimpleNamespace(body=body),
            provides=(),
        )

    kept, replaced = stored("two"), stored("three")
    # Each read of the engine makes new records, also of what has not changed.
    snapshots = [
        (kept, replaced),
        (stored("two"), stored("three")),
        (stored("two"), stored("three", b'{"changed": 1}')),
    ]
    probes = [{"one": _info(text)} for text in ("a", "b", "c")]

    async def verified() -> Any:
        return SimpleNamespace(servers=snapshots.pop(0))

    async def live() -> Any:
        return probes.pop(0)

    async def sdk() -> Any:
        return []

    source = CombinedFleetSource(verified=verified, live=live, sdk=sdk)
    for text in ("a", "b", "c"):
        assert [item.description for item in await source()] == [text]
    assert read[:2] == [kept, replaced] and len(read) == 3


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

    onboarding: Any = SimpleNamespace(_verified_release=refused)
    note = await FleetOnboarding._admit_release(
        onboarding, FleetEndpoint(name="one", url=INSIDE["url"]), auth=None
    )
    assert note["state"] == "unproven" and note["code"] and note["verified"] is False
    with pytest.raises(ReleaseVerificationError):
        await FleetOnboarding._admit_release(
            onboarding, FleetEndpoint(name="late", url=INSIDE["url"]), auth=None
        )
    # No session is needed: the connection itself asks for no release at all.
    no_session: Any = None
    admitted = await admit_connection("one", no_session, policy_for("one"))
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


LOCAL = {"command": "uvx", "args": ["local-mcp"]}


def _recorded(tmp_path: Any, **entries: Any) -> FakeEngine:
    """An engine after one start that recorded every server of this file."""
    engine, view = FakeEngine(), _view(tmp_path, **entries)
    registry = _registry(engine, view)
    registry.load()
    for name, item in view.configured.items():
        if item.kind == "connector":
            release_proof.keep_proof(name, "evidence")
            view.pack_effects = {**view.pack_effects, name: {"read": "read"}}
            view.pack_scopes = {**view.pack_scopes, name: frozenset()}
        else:
            view.first_seen[name] = {"tool:read": "digest"}
    registry.remember_packs()
    registry.remember_first_sight()
    return engine


@pytest.mark.spec("ARBORA-FLEET-R101.32")
@pytest.mark.parametrize(
    "entry", [INSIDE, LOCAL, OUTSIDE], ids=["connector", "stdio", "outside"]
)
async def test_a_server_taken_out_of_the_file_is_not_served_after_a_restart(
    tmp_path, caplog, entry: dict[str, Any]
) -> None:
    engine = _recorded(tmp_path, gone=entry, stays=INSIDE)
    view = _view(tmp_path, stays=INSIDE)
    registry = _registry(engine, view)
    with caplog.at_level("WARNING"):
        registry.load()
        registry.load()
    said = [r.getMessage() for r in caplog.records if "removed from" in r.getMessage()]
    assert said == ["not served, removed from the configuration: gone"]
    assert [item.name for item in view.snapshot()] == ["stays"]
    assert not policy_for("gone").callable
    # The engine still holds its pack; the pack alone gives no right to be contacted.
    raw = {"gone": dict(entry), "stays": dict(INSIDE), "never-recorded": dict(entry)}
    MCPMultiplexer._overlay_registry(raw)
    assert set(raw) == {"stays"}

    assert registry_faults() == {}  # the operator wanted it
    entry_ready = fleet_readiness()["fleet"]
    assert entry_ready == {"status": "ok", "removed_from_configuration": 1}
    assert removed_servers() == ("gone",)
    with pytest.raises(RegistryRefused, match="SERVER_UNKNOWN"):
        registry.set_desired("gone", "enabled", actor="op")

    swap, engine.compare_and_set_node = engine.compare_and_set_node, _refuse  # type: ignore[method-assign]
    with pytest.raises(EngineConflict):
        registry.set_desired("gone", "removed", actor="op")
    assert removed_servers() == ("gone",)  # a write that failed ends nothing
    engine.compare_and_set_node = swap  # type: ignore[method-assign]
    registry.set_desired("gone", "removed", actor="op")
    assert removed_servers() == ()
    assert "fleet-server:gone" in engine.nodes  # the record stays for history


@pytest.mark.spec("ARBORA-FLEET-R101.32")
def test_a_switch_off_counts_again_when_the_entry_returns(tmp_path) -> None:
    engine = FakeEngine()
    first = _registry(engine, _view(tmp_path, one=INSIDE, two=INSIDE))
    first.load()
    first.set_desired("one", "disabled", actor="op")
    first.set_desired("two", "disabled", actor="op")
    first.set_desired("two", "enabled", actor="op")
    without = _view(tmp_path, other=INSIDE)
    _registry(engine, without).load()
    assert {item.name for item in without.snapshot()} == {"other"}
    _registry(engine, _view(tmp_path, one=INSIDE, two=INSIDE)).load()
    assert not policy_for("one").callable and policy_for("two").callable


@pytest.mark.spec("ARBORA-FLEET-R101.32")
def test_a_server_added_at_run_time_needs_no_entry(tmp_path) -> None:
    engine = _recorded(tmp_path, gone=INSIDE, stays=INSIDE)
    registry = _registry(engine, _view(tmp_path, stays=INSIDE))
    registry.load()
    added = ServerRegistration(name="added", url="https://added.example/mcp")
    registry.register(added, actor="op")
    again = added.model_copy(update={"name": "gone"})
    registry.register(again, actor="op")  # its name is free for a person
    view = _view(tmp_path, stays=INSIDE)
    _registry(engine, view).load()
    assert {item.name for item in view.snapshot()} == {"added", "gone", "stays"}


@pytest.mark.spec("ARBORA-FLEET-R101.32")
@pytest.mark.parametrize("text", [None, "", "{", "{}", '{"mcpServers": {}}'])
def test_a_file_without_a_usable_entry_removes_nothing(
    tmp_path, monkeypatch, text: str | None
) -> None:
    from arbora.core import settings

    engine = _recorded(tmp_path, one=INSIDE)
    path = tmp_path / "mcp_config.json"
    path.unlink() if text is None else path.write_text(text)
    monkeypatch.setattr(settings, "mcp_config_path", lambda: path)
    config = SimpleNamespace(mcp_http_allowed_private_hosts=())
    mux: Any = SimpleNamespace(
        fleet=SimpleNamespace(config=config), install_registered=lambda: None
    )
    view = fleet_start.install_configured_fleet(mux)
    _registry(engine, view).load()
    assert [item.name for item in view.snapshot()] == ["one"]
    assert policy_for("one").callable
    assert set(registry_faults()) == {"fleet_file"}
    assert removed_servers() == ()


def _refuse(*_args: Any, **_kwargs: Any) -> bool:
    raise EngineConflict("refused")


@pytest.mark.spec("ARBORA-FLEET-R101.27")
def test_a_record_whose_event_failed_is_the_base_of_the_next_write(tmp_path) -> None:
    engine, view = FakeEngine(), _view(tmp_path, one=INSIDE)
    registry = _registry(engine, view)
    registry.load()
    release_proof.keep_proof("one", "evidence")
    view.pack_effects = {"one": {"read": "read"}}
    view.pack_scopes = {"one": frozenset()}
    event = registry._event
    registry._event = _refuse  # type: ignore[method-assign, assignment]
    registry.remember_packs()
    registry._event = event  # type: ignore[method-assign]
    view.pack_effects = {"one": {"read": "write"}}
    registry.remember_packs()
    assert release_proof.recorded_effects() == {"one": {"read": "write"}}
    stored = registry.get("one")
    assert stored is not None and stored.effects == {"read": "write"}


@pytest.mark.spec("ARBORA-FLEET-R101.27")
def test_a_failure_during_a_write_is_not_forgotten(tmp_path) -> None:
    engine, view = FakeEngine(), _view(tmp_path, one=INSIDE)
    registry = _registry(engine, view)
    registry.load()
    release_proof.keep_proof("one", "evidence")
    view.pack_effects = {"one": {"read": "read"}}
    view.pack_scopes = {"one": frozenset()}
    write = engine.create_node

    def fails_meanwhile(node_id: str, label: str, props: Any) -> bool:
        view.take_out(view.configured["one"], "RELEASE_DIGEST_MISMATCH")
        return write(node_id, label, props)

    engine.create_node = fails_meanwhile  # type: ignore[method-assign]
    registry.remember_packs()
    assert view.failed("one") == "RELEASE_DIGEST_MISMATCH"
    assert not policy_for("one").callable


@pytest.mark.spec("ARBORA-FLEET-R101.39")
def test_the_first_records_of_a_fleet_share_their_requests(tmp_path) -> None:
    engine = FakeEngine()
    view = _view(tmp_path, one=INSIDE, two=INSIDE, three=INSIDE)
    registry = _registry(engine, view)
    registry.load()
    for name in ("one", "two", "three"):
        release_proof.keep_proof(name, "evidence")
    requests: list[tuple[str, int]] = []

    def create_nodes(label: str, rows: Any) -> list[bool]:
        requests.append((label, len(rows)))
        return [
            node_id not in engine.nodes and engine.create_node(node_id, label, row)
            for node_id, row in rows
        ]

    engine.create_nodes = create_nodes  # type: ignore[attr-defined]
    scopes = {"one": frozenset({"crm:read"}), "two": frozenset[str]()}
    view.pack_effects = {"one": {"read": "read"}, "two": {"read": "write"}}
    view.pack_scopes = scopes
    registry.remember_packs()
    assert requests == [(REGISTRATION_LABEL, 2), (EVENT_LABEL, 2)]
    # One record exists now, and one does not; an unchanged fleet asks for nothing.
    view.pack_effects = {"one": {"read": "write"}, "three": {}}
    view.pack_scopes = {"one": scopes["one"], "three": frozenset()}
    registry.remember_packs()
    registry.remember_packs()
    assert len(requests) == 4
    again = _view(tmp_path, one=INSIDE, two=INSIDE, three=INSIDE)
    _registry(engine, again).load()
    known = {"one": {"read": "write"}, "two": {"read": "write"}, "three": {}}
    assert release_proof.recorded_effects() == known
    assert release_proof.recorded_scopes() == scopes | {"three": frozenset()}


@pytest.mark.spec("ARBORA-FLEET-R101.27")
def test_one_record_that_fails_does_not_keep_the_others_back(tmp_path, caplog) -> None:
    engine, view = FakeEngine(), _view(tmp_path, one=INSIDE, two=INSIDE)
    registry = _registry(engine, view)
    registry.load()
    for name in ("one", "two"):
        release_proof.keep_proof(name, "evidence")
    view.pack_effects = {"one": {"read": "read"}, "two": {}}
    view.pack_scopes = {"one": frozenset(), "two": frozenset()}
    write = engine.create_node

    def refuses_one(node_id: str, label: str, props: Any) -> bool:
        if node_id == "fleet-server:one":
            raise EngineConflict(node_id)
        return write(node_id, label, props)

    engine.create_node = refuses_one  # type: ignore[method-assign]
    registry.remember_packs()
    assert "one: pack-effects is not recorded" in caplog.text
    # A pack without tools is a pack too, also after a restart: a new tool of it asks.
    _registry(engine, _view(tmp_path, one=INSIDE, two=INSIDE)).load()
    effects = release_proof.recorded_effects()
    assert effects == {"two": {}}
    assert release_proof.known_effect(effects, "two", "new") == "destructive"


def _readers_of(registry: ConfiguredRegistry) -> tuple[int, tuple[str, ...]]:
    found = registry.get("one")
    assert found is not None
    return found.revision, found.readers


@pytest.mark.spec("ARBORA-FLEET-R101.72")
def test_the_readers_set_for_a_configured_server_hold_at_its_address(tmp_path) -> None:
    """The file names the address; who may read the records is what a person decided."""
    engine = FakeEngine()
    registry = _registry(engine, _view(tmp_path, one=INSIDE))
    revision, readers = _readers_of(registry)
    assert readers == ()
    done = registry.set_readers("one", ("usr:a",), revision=revision, actor="usr:admin")
    assert done.readers == _readers_of(registry)[1] == ("usr:a",)
    for entry, kept in ((INSIDE, ("usr:a",)), (OUTSIDE, ())):
        again = _registry(engine, _view(tmp_path, one=entry))
        assert _readers_of(again)[1] == kept
        assert [item.readers for item in again.load()] == [kept]


NOTES = {"url": "https://notes.example/mcp"}
PROVIDER = {
    "provider_id": "notes",
    "resource_url": "https://notes.example/mcp",
    "dynamic_client_registration": True,
}


@pytest.mark.spec("ARBORA-IDENTITY-R059")
def test_the_provider_of_a_server_comes_from_the_fleet_file(tmp_path: Path) -> None:
    entry = {**NOTES, "oauth_provider": PROVIDER}
    found = configured_registrations(_file(tmp_path, notes=entry))["notes"]
    assert found.child_config()["oauth_provider"] == PROVIDER


@pytest.mark.spec("ARBORA-IDENTITY-R059")
@pytest.mark.parametrize(
    "wrong",
    [
        {"oauth_provider": {**PROVIDER, "client_secret": "s"}},
        {"oauth_provider": "https://login.example"},
        {"oauth_provider": PROVIDER, "headers": {"X-Key": "env://NOTES_KEY"}},
    ],
)
def test_a_provider_that_can_not_be_used_leaves_the_server_out(
    wrong: dict[str, Any], tmp_path: Path
) -> None:
    assert configured_registrations(_file(tmp_path, notes={**NOTES, **wrong})) == {}
