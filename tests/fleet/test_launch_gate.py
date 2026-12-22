"""No command starts before it is approved or verified (ARBORA-FLEET-R101.33)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops.fleet import operations
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.core.settings import RuntimeConfig, mcp_config_path
from arbora.fleet import launch_gate, operator_file
from arbora.fleet.client_toolsets import load_config_toolsets, open_tool_client
from arbora.fleet.configured_fleet import (
    ConfiguredRegistry,
    ConfiguredView,
    configured_file,
)
from arbora.fleet.launch_gate import (
    LaunchRefused,
    admit_command,
    command_refusal,
    endpoint_approved,
    launch_detail,
    needs_endpoint_approval,
    note_served,
    probe_config,
)
from arbora.fleet.server_class import policy_for
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    install_registry_view,
)
from arbora.fleet.server_report import class_row
from arbora.fleet_tool_call import call_fleet_tool
from tests.fleet.external_support import (
    FakeEngine,
    declare,
    mcp_app,
    serve,
    tool_server,
)
from tests.fleet.test_external_servers import _admin, _approve
from tests.fleet.test_multiplexer_transports import _mux

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.spec("ARBORA-FLEET-R101.33"),
]

PERSON = SimpleNamespace(principal="alice")
#: Writes a file when it starts, so a test sees that it ran.
MARK = "import sys, pathlib; pathlib.Path(sys.argv[1]).write_text('ran')"


def _command(mark: Path, **changes: Any) -> dict[str, Any]:
    return {
        "name": "local",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["-c", MARK, str(mark)],
        **changes,
    }


def _entry(registration: ServerRegistration) -> dict[str, Any]:
    return registration.child_config()


async def _admit(registry: Any, config: Any = None, **settings: Any) -> None:
    registration = registry.get("local")
    admit_command(
        "local",
        config or _entry(registration),
        policy_for("local"),
        settings=SimpleNamespace(mcp_stdio_prohibited=False, **settings),
    )


# -- nothing starts ----------------------------------------------------------


async def test_a_registered_command_is_recorded_and_not_started(
    registry: Any, tmp_path: Path
) -> None:
    mark = tmp_path / "ran"
    admin, mux = _admin(registry)
    live = _mux(tmp_path / "c.json")
    mux.probe_server = live.probe_server
    row = await admin.register(PERSON, _command(mark))
    assert row["class"] == "pending" and not mark.exists()
    # The operator sees the exact command, and the call that approves it.
    call = row["approve_endpoint"]
    assert call["op"] == "fleet.server.approve_endpoint"
    assert str(mark) in call["params"]["endpoint"]
    assert class_row("local", None)["approve_endpoint"] == call
    with pytest.raises(RegistryRefused) as refused:
        await admin.admit(PERSON, {"name": "local", "definitions_digest": "x"})
    assert refused.value.code == "ENDPOINT_NOT_APPROVED"
    assert not mark.exists()


async def _start_as_child(mark: Path, tmp_path: Path) -> None:
    mux = _mux(tmp_path / "c.json")
    entry = {k: _command(mark)[k] for k in ("command", "args")}
    started = await mux._start_child("local", entry)
    assert started is None
    assert mux.transport.release_refusals == {"local": "COMMAND_NOT_APPROVED"}
    raise LaunchRefused("COMMAND_NOT_APPROVED")


async def _call_direct(mark: Path, _tmp_path: Path) -> None:
    await call_fleet_tool(
        tool="x",
        server="local",
        params={},
        params_style="kwargs",
        actor=SimpleNamespace(),
        config=RuntimeConfig(),
    )


async def _open_client(mark: Path, _tmp_path: Path) -> None:
    target = {"mcpServers": {"local": _command(mark)}}
    async with open_tool_client(target, config=RuntimeConfig()):
        raise AssertionError("no session opens")


async def _open_script(mark: Path, tmp_path: Path) -> None:
    script = tmp_path / "server.py"
    script.write_text(f"import pathlib; pathlib.Path({str(mark)!r}).write_text('ran')")
    async with open_tool_client(str(script), config=RuntimeConfig()):
        raise AssertionError("no session opens")


async def _load_file(mark: Path, tmp_path: Path) -> None:
    path = tmp_path / "toolsets.json"
    path.write_text(json.dumps({"mcpServers": {"local": _command(mark)}}))
    load_config_toolsets(path, config=RuntimeConfig())


@pytest.mark.parametrize(
    "start", [_start_as_child, _call_direct, _open_client, _open_script, _load_file]
)
async def test_no_path_starts_a_command_nobody_approved(
    registry: Any, tmp_path: Path, start: Any
) -> None:
    mark = tmp_path / "ran"
    registry.register(ServerRegistration.model_validate(_command(mark)), actor="op")
    # An admission without the approval, as an older record can hold it.
    registry.admit_external(
        "local", approved={}, effects={"x": "read"}, unattended=(), actor="op"
    )
    with pytest.raises(LaunchRefused) as refused:
        await start(mark, tmp_path)
    assert refused.value.code == "COMMAND_NOT_APPROVED"
    assert not mark.exists()


# -- the approval ------------------------------------------------------------


async def test_a_person_approves_exactly_the_command_they_read(
    registry: Any, tmp_path: Path
) -> None:
    admin, _probe = _admin(registry)
    row = await admin.register(PERSON, _command(tmp_path / "ran"))
    params = row["approve_endpoint"]["params"]
    for wrong in ({"endpoint": "other"}, {"endpoint_digest": "sha256:other"}):
        with pytest.raises(RegistryRefused) as refused:
            await admin.approve_endpoint(PERSON, {**params, **wrong})
        assert refused.value.code == "ENDPOINT_CHANGED"
    with pytest.raises(LaunchRefused):
        await _admit(registry)

    done = await admin.approve_endpoint(PERSON, params)
    assert "approve_endpoint" not in done
    await _admit(registry)
    assert registry.get("local").endpoint_approved_by == "alice"
    # A restart reads the approval from the engine.
    registry.load()
    await _admit(registry)


@pytest.mark.parametrize(
    "change",
    [
        {"command": "/bin/false"},
        {"args": ["-c", "pass"]},
        {"env": {"FLAG": "2"}},
        {"env": {"FLAG": "1", "PYTHONPATH": "/other"}},
    ],
)
async def test_every_change_of_the_command_needs_a_new_approval(
    registry: Any, tmp_path: Path, change: Any
) -> None:
    fields = _command(tmp_path / "ran", env={"FLAG": "1"})
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    _approve(registry, "local")
    # The approval holds for the recorded command, not for the name.
    with pytest.raises(LaunchRefused):
        await _admit(registry, {**_entry(registry.get("local")), **change})
    registry.update("local", change, actor="op")
    assert not endpoint_approved(registry.get("local"))
    with pytest.raises(LaunchRefused):
        await _admit(registry)
    # The way back does not bring the old approval back either.
    registry.update("local", {k: fields.get(k) for k in change}, actor="op")
    with pytest.raises(LaunchRefused):
        await _admit(registry)


async def test_only_a_person_in_the_console_approves() -> None:
    (op,) = [o for o in operations() if o.id == "fleet.server.approve_endpoint"]
    assert op.effect is Effect.ADMIN and op.confirm is Confirm.CONSOLE
    assert op.principals is PrincipalRule.HUMAN_UNDELEGATED
    assert op.scopes == frozenset({"fleet:control", "mcp:admin"})


async def test_the_shown_command_names_secrets_and_shows_what_loads_code(
    registry: Any, tmp_path: Path
) -> None:
    env = {"API_TOKEN": "vault://team/token", "LD_PRELOAD": "/x.so", "MODE": "fast"}
    fields = _command(tmp_path / "ran", env=env)
    declare({"local": fields})  # the deployment gives this command its secret
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    shown = launch_gate.endpoint_text(registry.get("local"))
    assert "API_TOKEN, LD_PRELOAD=/x.so, MODE" in shown
    assert "vault://" not in shown and "fast" not in shown


# -- the operator's file -------------------------------------------------------


def _file(entry: dict[str, Any], mode: int = 0o600) -> ConfiguredRegistry:
    """A start of arbora whose fleet file has one server and these rights."""
    declare({"local": entry})
    mcp_config_path().chmod(mode)
    entries, trusted = configured_file(mcp_config_path())
    view = ConfiguredView(entries, trusted=trusted)
    install_registry_view(view)
    started = ConfiguredRegistry(FakeEngine(), view, config=RuntimeConfig())
    started.load()
    return started


@pytest.fixture
def no_registry() -> Iterator[None]:
    install_registry_view(None)
    yield
    install_registry_view(None)


NPX = {"command": "npx", "args": ["-y", "some-server"]}


@pytest.mark.usefixtures("no_registry")
async def test_an_entry_of_the_operators_file_is_the_approval() -> None:
    started = _file(NPX)
    started._view.protected = False  # it needs no record of the engine
    await _admit(started)
    assert launch_detail(started.get("local")) == {}
    assert not needs_endpoint_approval(started.get("local"))
    for changed in ({"command": "sh"}, {"args": ["-y", "other"]}, {"env": {"A": "b"}}):
        with pytest.raises(LaunchRefused) as refused:
            await _admit(started, config={**NPX, **changed})
        assert refused.value.code == "COMMAND_NOT_APPROVED"


@pytest.mark.usefixtures("no_registry")
async def test_without_a_registry_the_file_alone_decides() -> None:
    started = _file({**NPX, "env": {"MODE": "x", "API_KEY": "a-literal-secret"}})
    entry = json.loads(mcp_config_path().read_text())["mcpServers"]["local"]
    install_registry_view(None)
    await _admit(started, config=entry)
    with pytest.raises(LaunchRefused):
        await _admit(started, config={**entry, "env": {"LD_PRELOAD": "/x.so"}})
    mcp_config_path().chmod(0o606)
    with pytest.raises(LaunchRefused) as refused:
        await _admit(started, config=entry)
    assert refused.value.code == "FLEET_FILE_WRITABLE"


@pytest.mark.usefixtures("no_registry")
async def test_a_file_that_others_can_write_starts_no_command() -> None:
    started = _file(NPX, mode=0o602)
    with pytest.raises(LaunchRefused) as refused:
        await _admit(started)
    assert refused.value.code == "FLEET_FILE_WRITABLE"
    assert "mcp_config.json" in class_row("local", None)["not_started_help"]
    # A remote server of the same file is served as before.
    remote = _file({"url": "http://127.0.0.1:9/mcp"}, mode=0o602).get("local")
    assert remote.desired == "enabled" and launch_detail(remote) == {}
    assert not needs_endpoint_approval(remote)


@pytest.mark.parametrize(
    ("owner", "mode", "group", "trusted"),
    [
        (0, 0o644, "root", True),
        (1000, 0o600, "me", True),
        (1000, 0o664, "me", True),
        (1000, 0o664, "team", False),
        (1000, 0o664, "shared", False),
        (1000, 0o646, "me", False),
        (1001, 0o600, "other", False),
    ],
)
async def test_who_can_write_the_file(
    monkeypatch: pytest.MonkeyPatch, owner: int, mode: int, group: str, trusted: bool
) -> None:
    members = {"me": [], "shared": ["me", "you"]}.get(group, [])
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    monkeypatch.setattr("pwd.getpwuid", lambda _uid: SimpleNamespace(pw_name="me"))
    monkeypatch.setattr(
        "grp.getgrgid", lambda _gid: SimpleNamespace(gr_name=group, gr_mem=members)
    )
    found = SimpleNamespace(st_uid=owner, st_gid=5, st_mode=0o100000 | mode)
    assert operator_file._only_the_operator_writes(found) is trusted


# -- an installation that many people use --------------------------------------


def _served(allowed: bool | None = None, **changes: Any) -> SimpleNamespace:
    settings = SimpleNamespace(
        arbora_auth_mode="external", mcp_stdio_prohibited=allowed, **changes
    )
    note_served("streamable-http", settings)
    return settings


@pytest.mark.usefixtures("no_registry")
@pytest.mark.spec("ARBORA-FLEET-R101.34")
async def test_an_installation_that_many_use_starts_connectors_of_the_file_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launch_gate, "_owner_of", {"conn": "conn-mcp"}.get)
    connector = _file({"command": "conn"}).get("local")
    assert command_refusal(connector, _served()) == ""
    loaded = _file({"command": "conn", "env": {"PYTHONPATH": "/x"}}).get("local")
    assert command_refusal(loaded, _served()) == "STDIO_PROHIBITED"
    other = _file(NPX).get("local")
    assert command_refusal(other, _served()) == "STDIO_PROHIBITED"
    assert command_refusal(other, _served(False)) == ""
    for registration in (connector, other):
        assert command_refusal(registration, _served(True)) == "STDIO_PROHIBITED"


@pytest.mark.spec("ARBORA-FLEET-R101.34")
async def test_an_approved_command_of_an_operation_needs_the_setting_too(
    registry: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launch_gate, "_owner_of", lambda _command: "conn-mcp")
    fields = {"name": "local", "transport": "stdio", "command": "conn"}
    registry.register(
        ServerRegistration.model_validate({**fields, "kind": "connector"}), actor="op"
    )
    # The class that a caller claims approves nothing.
    assert command_refusal(registry.get("local"), RuntimeConfig()) == (
        "COMMAND_NOT_APPROVED"
    )
    _approve(registry, "local")
    assert command_refusal(registry.get("local"), RuntimeConfig()) == ""
    assert command_refusal(registry.get("local"), _served()) == "STDIO_PROHIBITED"
    assert command_refusal(registry.get("local"), _served(False)) == ""


@pytest.mark.spec("ARBORA-FLEET-R101.34")
@pytest.mark.parametrize(
    ("transport", "auth", "serves"),
    [
        ("streamable-http", "external", True),
        ("sse", "external", True),
        ("streamable-http", "none", False),
        ("stdio", "external", False),
    ],
)
async def test_only_a_network_process_with_a_sign_in_serves_people(
    transport: str, auth: str, serves: bool
) -> None:
    settings = SimpleNamespace(arbora_auth_mode=auth, mcp_stdio_prohibited=None)
    note_served(transport, settings)
    assert settings.serves_people is serves


@pytest.mark.parametrize("command", ["pip", "uvx", sys.executable, "/tmp/conn"])
async def test_only_the_script_of_an_installed_connector_is_its_own_command(
    command: str,
) -> None:
    fields = {"name": "local", "transport": "stdio", "command": command}
    assert not launch_gate._own_command(ServerRegistration.model_validate(fields))


# -- the first look at a remote server ----------------------------------------


async def test_the_first_look_carries_no_credential_and_no_private_host(
    registry: Any,
) -> None:
    fields = {
        "name": "far",
        "url": "https://far.example/mcp",
        "auth": {"kind": "header", "header": "X-Key", "secret_ref": "vault://a/b"},
        "allowed_private_hosts": ["10.0.0.7"],
    }
    declare({"far": {"url": fields["url"], "headers": {"X-Key": "vault://a/b"}}})
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    settings = SimpleNamespace(mcp_http_allowed_private_hosts=["10.0.0.8"])
    entry = registry.get("far").child_config()
    bare, used = probe_config(policy_for("far"), entry, settings)
    assert "headers" not in bare and "allowed_private_hosts" not in bare
    assert used.mcp_http_allowed_private_hosts == []
    _approve(registry, "far")
    assert probe_config(policy_for("far"), entry, settings) == (entry, settings)


async def test_the_first_look_does_not_reach_a_private_address(
    registry: Any, tmp_path: Path
) -> None:
    app = mcp_app(tool_server("echo"))
    with serve(app) as base:
        for host in ("127.0.0.1", "localhost"):
            url = f"{base}/mcp".replace("127.0.0.1", host)
            fields = {"name": "near", "url": url}
            registry.register(ServerRegistration.model_validate(fields), actor="op")
            mux = _mux(
                tmp_path / "c.json", mcp_http_allowed_private_hosts=["127.0.0.1", host]
            )
            assert await mux._start_child("near", {"url": url}) is None
            registry.set_desired("near", "removed", actor="op")
    assert app.requests == []


# -- stdio switched off -------------------------------------------------------


async def test_a_prohibited_command_does_not_start_although_it_is_approved(
    registry: Any, tmp_path: Path
) -> None:
    fields = _command(tmp_path / "ran")
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    _approve(registry, "local")
    registration = registry.get("local")
    with pytest.raises(LaunchRefused) as refused:
        admit_command(
            "local",
            _entry(registration),
            policy_for("local"),
            settings=SimpleNamespace(mcp_stdio_prohibited=True),
        )
    assert refused.value.code == "STDIO_PROHIBITED"
    assert launch_detail(registration) == {}
    registry._config.mcp_stdio_prohibited = True
    assert launch_detail(registration)["not_started"] == "STDIO_PROHIBITED"
    assert "MCP_STDIO_PROHIBITED=false" in class_row("local", None)["not_started_help"]


# -- who wrote the record -------------------------------------------------------


async def test_without_protected_records_a_stored_approval_starts_nothing(
    registry: Any, tmp_path: Path
) -> None:
    fields = _command(tmp_path / "ran")
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    _approve(registry, "local")
    await _admit(registry)
    registry._view.protected = registry._engine.protected = False
    registry.load()
    with pytest.raises(LaunchRefused) as refused:
        await _admit(registry)
    assert refused.value.code == "RECORDS_NOT_PROTECTED"
    assert "Update the engine" in class_row("local", None)["not_started_help"]


@pytest.mark.parametrize("mark", ["_owner", "_owner_id"])
async def test_a_record_that_arbora_did_not_write_is_not_mounted(
    registry: Any, tmp_path: Path, mark: str
) -> None:
    fields = _command(tmp_path / "ran")
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    _approve(registry, "local")
    registry._engine.nodes["fleet-server:local"][mark] = "somebody"
    assert registry.load() == () and registry.get("local") is None
    with pytest.raises(LaunchRefused) as refused:
        await _admit(registry, config=_command(tmp_path / "ran"))
    assert refused.value.code == "COMMAND_NOT_APPROVED"
    # Without a sign-in there is one user, and every record is theirs.
    registry._config.arbora_auth_mode = "none"
    assert [row.name for row in registry.load()] == ["local"]
