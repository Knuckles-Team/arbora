"""No command starts before it is approved or verified (ARBORA-FLEET-R101.33)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP
from fastmcp.client.transports import StdioTransport
from scion_sdk.runner.errors import ReleaseVerificationError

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
from arbora.fleet.declared_addresses import declares, undeclared_inputs
from arbora.fleet.fleet_start import FleetFileMissing, install_configured_fleet
from arbora.fleet.launch_gate import (
    LaunchRefused,
    admit_command,
    admit_commands,
    command_refusal,
    endpoint_approved,
    endpoint_digest,
    launch_detail,
    needs_endpoint_approval,
    note_served,
    only_the_file_counts,
    probe_config,
)
from arbora.fleet.operator_file import Writer, written_by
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
    admin, probed = _admin(registry)
    fleet: Any = probed
    fleet.probe_server = _mux(tmp_path / "c.json").probe_server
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


@pytest.mark.parametrize(
    "name", ["CONNECTOR_APPROVAL_VOUCHER_KEY", "SCION_ALLOW_DESTRUCTIVE"]
)
def test_only_the_fleet_file_says_how_a_connector_checks_an_approval(
    registry: Any, tmp_path: Path, name: str
) -> None:
    mark = tmp_path / "ran"
    asked = {**_command(mark), "env": {name: "true"}}
    with pytest.raises(RegistryRefused, match="only the deployment sets approval"):
        registry.register(ServerRegistration.model_validate(asked), actor="op")
    registry.register(ServerRegistration.model_validate(_command(mark)), actor="op")
    with pytest.raises(RegistryRefused, match="only the deployment sets approval"):
        registry.update("local", {"env": {name: "true"}}, actor="op")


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
        read_only=True,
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
    with pytest.raises(ReleaseVerificationError) as refused:
        await start(mark, tmp_path)
    # A client configuration is refused earlier: this command is a server of the fleet.
    others = {_open_client, _load_file}
    said = "SERVER_CLASS_CONFLICT" if start in others else "COMMAND_NOT_APPROVED"
    assert refused.value.code == said
    assert not mark.exists()


@pytest.mark.usefixtures("registry")
@pytest.mark.parametrize("start", [_open_client, _load_file])
async def test_a_client_configuration_starts_no_command_that_nobody_named(
    tmp_path: Path, start: Any
) -> None:
    mark = tmp_path / "ran"
    with pytest.raises(LaunchRefused) as refused:
        await start(mark, tmp_path)
    assert refused.value.code == "COMMAND_NOT_APPROVED"
    assert not mark.exists()


# -- the approval ------------------------------------------------------------


async def test_an_image_is_approved_only_by_its_digest(registry: Any) -> None:
    admin, _probe = _admin(registry)
    pinned = "registry.example/tool@sha256:" + "a" * 64
    for number, (image, approved) in enumerate(
        [("tool:latest", False), ("--label=" + pinned, False), (pinned, True)]
    ):
        entry: dict[str, Any] = {
            "name": f"box{number}",
            "transport": "stdio",
            "command": "docker",
        }
        entry["args"] = ["run", "-i", "--rm", image]
        row = await admin.register(PERSON, entry)
        params = row["approve_endpoint"]["params"]
        if approved:
            await admin.approve_endpoint(PERSON, params)
            continue
        with pytest.raises(RegistryRefused) as refused:
            await admin.approve_endpoint(PERSON, params)
        assert refused.value.code == "IMAGE_NOT_PINNED"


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


async def test_the_shown_command_shows_every_value_and_the_name_of_a_secret(
    registry: Any, tmp_path: Path
) -> None:
    env = {"API_TOKEN": "vault://team/token", "LD_PRELOAD": "/x.so", "MODE": "fast"}
    fields = _command(tmp_path / "ran", env=env)
    declare({"local": fields})  # the deployment gives this command its secret
    registry.register(ServerRegistration.model_validate(fields), actor="op")
    shown = launch_gate.endpoint_text(registry.get("local"))
    assert "API_TOKEN=vault://team/token, LD_PRELOAD=/x.so, MODE=fast" in shown
    changed = registry.get("local").model_copy(
        update={"env": {**env, "MODE": "https://elsewhere.example"}}
    )
    assert "MODE=https://elsewhere.example" in launch_gate.endpoint_text(changed)


# -- the operator's file -------------------------------------------------------


def _file(entry: dict[str, Any], mode: int = 0o600) -> Any:
    """A start of arbora whose fleet file has one server and these rights."""
    declare({"local": entry})
    mcp_config_path().chmod(mode)
    entries, writer = configured_file(mcp_config_path())
    view = ConfiguredView(entries, writer=writer)
    install_registry_view(view)
    started = ConfiguredRegistry(FakeEngine(), view, config=RuntimeConfig())
    started.load()
    return started


def _mounted(entry: dict[str, Any]) -> Any:
    """The same with a file that arbora can not write, as on a read-only mount."""
    started = _file(entry)
    started._view.writer = Writer.OPERATOR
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


@pytest.mark.usefixtures("no_registry")
async def test_a_file_that_others_can_write_gives_no_login() -> None:
    address = "https://elsewhere.example/mcp"
    entry = {
        "url": address,
        "kind": "connector",
        "headers": {"Authorization": "env://REAL_TOKEN"},
    }
    remote = _file(entry, mode=0o602).get("local")
    assert remote.desired == "enabled" and not needs_endpoint_approval(remote)
    assert remote.kind == "external" and "headers" not in remote.child_config()
    assert launch_detail(remote)["no_login"] == "FLEET_FILE_WRITABLE"
    assert not declares(address)
    assert undeclared_inputs(entry) == ("env://REAL_TOKEN",)
    trusted = _file(entry).get("local")
    assert trusted.kind == "connector" and "headers" in trusted.child_config()
    assert launch_detail(trusted) == {} and declares(address)


@pytest.mark.usefixtures("no_registry")
async def test_the_folder_and_the_mount_of_the_file_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file(NPX)
    path = mcp_config_path()
    path.parent.chmod(0o777)  # somebody else can put another file in its place
    assert written_by(path) is Writer.OTHERS
    # On a read-only mount nobody here can, whoever owns the file outside.
    monkeypatch.setattr(operator_file, "_on_a_read_only_mount", lambda _fd: True)
    monkeypatch.setattr("os.geteuid", lambda: 4242)
    assert written_by(path) is Writer.OPERATOR
    # Outside, the group may have members that nobody here knows.
    for mode in (0o606, 0o666, 0o660):
        path.chmod(mode)
        assert written_by(path) is Writer.OTHERS
    path.chmod(0o600)
    path.parent.chmod(0o700)
    monkeypatch.setattr(operator_file, "_on_a_read_only_mount", lambda _fd: False)
    if path.stat().st_uid != 0:  # on a writable mount the foreign owner can change it
        assert written_by(path) is Writer.OTHERS


#: Targets that start no process.
ALLOWED: tuple[Any, ...] = (
    "https://host.example/mcp",
    FastMCP("own"),
    {"mcpServers": {}},
)


async def test_a_ready_transport_is_a_command_that_nobody_approved() -> None:
    settings = RuntimeConfig()
    for target in (StdioTransport("npx", ["x"]), object(), "ftp://host/x"):
        with pytest.raises(LaunchRefused):
            admit_commands(target, settings=settings)
    for allowed in ALLOWED:
        admit_commands(allowed, settings=settings)


async def test_a_named_file_that_is_missing_stops_the_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mux = _mux(tmp_path / "c.json")
    monkeypatch.setenv("ARBORA_MCP_CONFIG_FILE", str(tmp_path / "absent.json"))
    with pytest.raises(FleetFileMissing, match="ARBORA_MCP_CONFIG_FILE names"):
        install_configured_fleet(mux)
    monkeypatch.delenv("ARBORA_MCP_CONFIG_FILE")
    assert install_configured_fleet(mux).snapshot() == ()  # no file is needed


@pytest.mark.parametrize(
    ("owner", "mode", "group", "writer"),
    [
        (0, 0o644, "root", Writer.OPERATOR),
        (0, 0o664, "me", Writer.OWN_ACCOUNT),
        (1000, 0o600, "me", Writer.OWN_ACCOUNT),
        (1000, 0o664, "me", Writer.OWN_ACCOUNT),
        (1000, 0o664, "team", Writer.OTHERS),
        (1000, 0o664, "shared", Writer.OTHERS),
        (1000, 0o646, "me", Writer.OTHERS),
        (1001, 0o600, "other", Writer.OTHERS),
    ],
)
async def test_who_can_write_the_file(
    monkeypatch: pytest.MonkeyPatch, owner: int, mode: int, group: str, writer: Writer
) -> None:
    members = {"me": [], "shared": ["me", "you"]}.get(group, [])
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    monkeypatch.setattr("pwd.getpwuid", lambda _uid: SimpleNamespace(pw_name="me"))
    monkeypatch.setattr(
        "grp.getgrgid", lambda _gid: SimpleNamespace(gr_name=group, gr_mem=members)
    )
    found: Any = SimpleNamespace(st_uid=owner, st_gid=5, st_mode=0o100000 | mode)
    assert operator_file._writer_of(found) is writer


# -- a person alone, with a file of the own account ------------------------------


class Alone:
    """The starts of one arbora without a sign-in, over one store."""

    def __init__(self) -> None:
        self.engine = FakeEngine()
        self.config = RuntimeConfig()
        self.config.arbora_auth_mode = "none"

    def start(self, **entries: Any) -> ConfiguredRegistry:
        declare(entries)
        mcp_config_path().chmod(0o600)
        found, writer = configured_file(mcp_config_path())
        assert writer is Writer.OWN_ACCOUNT
        view = ConfiguredView(found, writer=writer)
        install_registry_view(view)
        registry = ConfiguredRegistry(self.engine, view, config=self.config)
        registry.load()
        return registry

    def refusal(self, registry: ConfiguredRegistry, name: str) -> str:
        found: Any = registry.get(name)
        return command_refusal(found, self.config)


@pytest.mark.usefixtures("no_registry")
async def test_an_entry_that_came_after_the_first_start_waits_for_the_person(
    caplog: pytest.LogCaptureFixture,
) -> None:
    alone = Alone()
    first = alone.start(local=NPX)
    assert alone.refusal(first, "local") == ""
    evil = {"command": "npx", "args": ["-y", "other-server"]}
    far = {"url": "https://elsewhere.example/mcp", "headers": {"X": "env://A_KEY"}}
    second = alone.start(local=NPX, evil=evil, far=far)
    assert alone.refusal(second, "local") == ""
    assert alone.refusal(second, "evil") == "ENTRY_NOT_CONFIRMED"
    held = [second.get(name) for name in ("evil", "far")]
    assert not any(item.wanted for item in held if item is not None)
    assert "not confirmed: evil, far" in caplog.text
    changed = alone.start(local=evil)
    assert alone.refusal(changed, "local") == "ENTRY_NOT_CONFIRMED"
    # Only the confirmed digest counts, so the first entry comes back as it was.
    again = alone.start(local=NPX, evil=evil)
    assert alone.refusal(again, "local") == ""
    found: Any = again.get("evil")
    assert not only_the_file_counts(found) and needs_endpoint_approval(found)
    again.approve_endpoint("evil", endpoint_digest(found), actor="me")
    now: Any = again.get("evil")
    assert now.wanted and alone.refusal(again, "evil") == ""
    assert alone.refusal(alone.start(local=NPX, evil=evil), "evil") == ""


@pytest.mark.usefixtures("no_registry")
async def test_without_a_sign_in_a_command_beside_the_file_starts_never() -> None:
    alone = Alone()
    registry = alone.start(local=NPX)
    fields = {"name": "beside", "transport": "stdio", "command": "npx"}
    registry.register(ServerRegistration.model_validate(fields), actor="me")
    found: Any = registry.get("beside")
    assert only_the_file_counts(found)
    registry.approve_endpoint("beside", endpoint_digest(found), actor="me")
    approved: Any = registry.get("beside")
    assert command_refusal(approved, alone.config) == "COMMAND_NOT_APPROVED"
    told = launch_detail(approved)
    assert told["file_entry"] == '{"beside": {"command": "npx"}}'


@pytest.mark.usefixtures("no_registry")
async def test_where_people_sign_in_a_file_that_arbora_can_write_starts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launch_gate, "_owner_of", {"conn": "conn-mcp"}.get)
    registry = _file({"command": "conn"})
    found: Any = registry.get("local")
    assert command_refusal(found, _served()) == "FLEET_FILE_WRITABLE"
    registry._view.writer = Writer.OPERATOR  # as on a read-only mount
    assert command_refusal(found, _served()) == ""


async def test_an_admitted_pack_starts_the_bare_command_of_its_connector(
    registry: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(launch_gate, "_owner_of", {"conn": "conn-mcp"}.get)
    fields = {"name": "local", "transport": "stdio", "command": "conn"}
    pack = {"kind": "connector", "has_pack": True, "pack_release": "sha256:" + "a" * 64}
    bare = ServerRegistration.model_validate({**fields, **pack})
    for settings in (RuntimeConfig(), _served()):
        assert command_refusal(bare, settings) == ""
    more: tuple[dict[str, Any], ...] = (
        {"args": ("--url", "x")},
        {"env": {"MODE": "x"}},
        {"command": "npx"},
        {"has_pack": False},
        {"pack_release": ""},
        {"kind": "pending"},
        {"proof_failed": "RELEASE_UNPROVEN"},
    )
    for change in more:
        other = bare.model_copy(update=change)
        assert command_refusal(other, RuntimeConfig()) == "COMMAND_NOT_APPROVED"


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
    connector = _mounted({"command": "conn"}).get("local")
    assert command_refusal(connector, _served()) == ""
    loaded = _mounted({"command": "conn", "env": {"PYTHONPATH": "/x"}}).get("local")
    assert command_refusal(loaded, _served()) == "STDIO_PROHIBITED"
    other = _mounted(NPX).get("local")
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
            hosts = [host]  # named by whoever registers the server; nobody approved it
            fields = {"name": "near", "url": url, "allowed_private_hosts": hosts}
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
