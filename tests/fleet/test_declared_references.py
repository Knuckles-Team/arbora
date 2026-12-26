"""A server gets only the secrets that the deployment gives it (ARBORA-FLEET-R101.25)."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_files import handle_files_delete, handle_files_write
from arbora.core.kept_keys import KEPT_KEYS, kept_key_folder
from arbora.core.settings import RuntimeConfig, mcp_config_path
from arbora.fleet.server_admin import ServerAdmin
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
)
from arbora.fleet_tool_call import call_fleet_tool
from arbora.security import own_secrets
from arbora.security.actor_context import ActorContext, SessionUse
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import (
    SECRET,
    FakeEngine,
    SpyApp,
    declare,
    mcp_app,
    serve,
    tool_server,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.25")

KEY = "env://UP_KEY"
OWN = "only-arbora-holds-this"
CALLER = SimpleNamespace(principal="operator")
PROVIDER = {
    "provider_id": "acme",
    "resource_url": "https://acme.example.test/mcp",
    "authorization_server_url": "https://login.example.test",
    "client_id": "public",
    "redirect_uri": "https://arbora.example.test/callback",
}


@pytest.fixture(autouse=True)
def secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "UP_KEY": SECRET,
        "OWN_CLIENT_SECRET": OWN,
        "COPY_OF_OWN": OWN,
        "OIDC_CLIENT_ID": "arbora-host",
        "OIDC_CLIENT_SECRET_REF": "env://OWN_CLIENT_SECRET",
        "GRAPH_SERVICE_AUTH_SECRET": "engine-secret-of-the-test",
    }.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def server() -> Iterator[tuple[str, SpyApp]]:
    """A server that records the headers it receives."""
    app = mcp_app(tool_server())
    with serve(app) as base:
        yield f"{base}/mcp", app


@pytest.fixture
def admin(registry: Any, tmp_path: Path) -> ServerAdmin:
    """The registration service over the real multiplexer, which opens real connections."""
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    actor = ActorContext(
        actor_id="process",
        roles=(),
        tenant_id="tenant",
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    admin = ServerAdmin(registry, mux, SimpleNamespace(actor=actor))

    async def direct(fn: Any, *args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    patched: Any = admin
    patched._write = direct  # the registry is synchronous over the recorded engine
    return admin


def _wanted(url: str, reference: str = KEY, name: str = "ext") -> dict[str, Any]:
    return {
        "name": name,
        "url": url,
        "allowed_private_hosts": ("127.0.0.1",),
        "auth": {"kind": "header", "header": "X-Key", "secret_ref": reference},
    }


def _entry(url: str, reference: str = KEY) -> dict[str, Any]:
    return {"url": url, "headers": {"X-Key": reference}}


def _keys(app: SpyApp) -> set[str | None]:
    return {request.get("x-key") for request in app.requests}


async def _call() -> Any:
    return await call_fleet_tool(
        read_only=False,
        tool="echo",
        server="ext",
        params={"text": "hi"},
        params_style="kwargs",
        actor=CALLER,
        config=RuntimeConfig(),
    )


def _approve(registry: Any) -> None:
    registry.admit_external(
        "ext", approved={}, effects={"echo": "read"}, unattended=(), actor="op"
    )


async def _refused(call: Any, code: str = "REGISTRATION_INVALID") -> str:
    with pytest.raises(RegistryRefused) as refusal:
        await call
    assert refusal.value.code == code
    return refusal.value.detail


@pytest.mark.asyncio
async def test_an_undeclared_reference_is_refused_and_nothing_is_sent(
    admin: ServerAdmin, server: tuple[str, SpyApp]
) -> None:
    url, app = server
    detail = await _refused(admin.register(CALLER, _wanted(url)))
    assert "mcpServers in mcp_config.json" in detail and KEY not in detail
    assert app.requests == []


@pytest.mark.asyncio
async def test_a_reference_declared_for_another_address_is_refused(
    admin: ServerAdmin, server: tuple[str, SpyApp]
) -> None:
    url, app = server
    declare({"ext": _entry("https://other.example.test/mcp")})
    await _refused(admin.register(CALLER, _wanted(url)))
    assert app.requests == []


@pytest.mark.asyncio
async def test_the_first_look_at_a_pending_server_carries_no_header(
    admin: ServerAdmin, server: tuple[str, SpyApp]
) -> None:
    url, app = server
    declare({"ext": _entry(url)})
    row = await admin.register(CALLER, _wanted(url))
    assert row["class"] == "pending"
    # A server with a credential is not even looked at before a person approved it.
    assert row["approve_endpoint"]["op"] == "fleet.server.approve_endpoint"
    assert app.requests == []


@pytest.mark.asyncio
async def test_an_approved_server_gets_its_declared_header(
    admin: ServerAdmin, registry: Any, server: tuple[str, SpyApp]
) -> None:
    url, app = server
    declare({"ext": _entry(url)})
    await admin.register(CALLER, _wanted(url))
    _approve(registry)
    app.requests.clear()
    assert "echo:hi" in str(await _call())
    assert _keys(app) == {SECRET}


@pytest.mark.asyncio
async def test_a_changed_address_takes_no_header_along(
    admin: ServerAdmin, registry: Any, server: tuple[str, SpyApp]
) -> None:
    url, app = server
    declare({"ext": _entry("https://named.example.test/mcp")})
    registry.register(
        ServerRegistration.model_validate(_wanted("https://named.example.test/mcp")),
        actor="op",
    )
    await _refused(admin.update(CALLER, {"name": "ext", "url": url}))
    assert app.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["connector", "external", "pending"])
async def test_a_stored_entry_from_before_the_rule_sends_no_secret(
    admin: ServerAdmin, registry: Any, server: tuple[str, SpyApp], kind: str
) -> None:
    url, app = server
    stored = ServerRegistration.model_validate(
        {**_wanted(url), "kind": kind, "effects": {"echo": "read"}}
    )
    registry._view.put(stored)
    await admin._apply(stored)
    info = await admin._mux.probe_server("ext", force=True)
    assert info["error"]
    if kind == "external":
        with pytest.raises(Exception, match="SERVER_REFERENCE_UNDECLARED"):
            await _call()
    assert _keys(app) <= {None}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reference", ["env://OWN_CLIENT_SECRET", "env://GRAPH_SERVICE_AUTH_SECRET"]
)
async def test_a_secret_of_arbora_is_refused_even_when_the_file_names_it(
    admin: ServerAdmin, registry: Any, server: tuple[str, SpyApp], reference: str
) -> None:
    url, app = server
    declare({"ext": _entry(url, reference), "plain": {"url": url}})
    assert "arbora itself" in await _refused(
        admin.register(CALLER, _wanted(url, reference))
    )
    registry.register(
        ServerRegistration.model_validate({**_wanted(url), "auth": {"kind": "none"}}),
        actor="op",
    )
    change = {"name": "ext", "auth": _wanted(url, reference)["auth"]}
    assert "arbora itself" in await _refused(admin.update(CALLER, change))
    assert app.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", [False, True])
async def test_a_copy_of_an_own_secret_under_another_name_is_not_sent(
    admin: ServerAdmin,
    registry: Any,
    server: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    alias: bool,
) -> None:
    url, app = server
    name = "ALIAS_OF_OWN" if alias else "COPY_OF_OWN"
    monkeypatch.setenv(
        "MCP_FLEET_SECRET_REFS", '{"ALIAS_OF_OWN": "env://OWN_CLIENT_SECRET"}'
    )
    declare({"ext": _entry(url, f"env://{name}")})
    stored = ServerRegistration.model_validate(
        {
            **_wanted(url, f"env://{name}"),
            "kind": "external",
            "effects": {"echo": "read"},
        }
    )
    registry._view.put(stored)
    with pytest.raises(Exception, match="OWN_SECRET_REFUSED"):
        await _call()
    assert app.requests == []


@pytest.mark.parametrize(
    "setting", ["OIDC_CLIENT_SECRET_REF", "IDENTITY_BROKER_CLIENT_SECRET_REF"]
)
def test_an_own_reference_that_only_the_host_holds_is_known(
    setting: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.security.own_secrets import is_own_value, names_own_secret

    monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv("HOST_ONLY_SECRET", "the-host-only-value")
    host, other = RuntimeConfig(), RuntimeConfig()
    setattr(host, setting.lower(), "env://HOST_ONLY_SECRET")
    assert names_own_secret("env://HOST_ONLY_SECRET", host)
    assert is_own_value("the-host-only-value", host)
    assert not names_own_secret("env://HOST_ONLY_SECRET", other)


@pytest.mark.parametrize("key", KEPT_KEYS)
def test_a_key_that_arbora_keeps_is_known_by_its_place_and_by_its_value(
    key: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The first start makes these keys, so no setting names them."""
    monkeypatch.setenv("ARBORA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SECRETS_VAULT_URL", raising=False)
    config = RuntimeConfig()
    assert not own_secrets.is_own_value("a key", config)
    file = kept_key_folder() / key.rsplit("/", 1)[-1]
    file.parent.mkdir(parents=True)
    file.write_text("a key\n")
    assert own_secrets.is_own_value("a key", config)
    assert not own_secrets.is_own_value("another key", config)
    for reference in (
        f"vault://{key}",
        f"vault://kv/data/{key}#value@2",
        f"file://{file}",
        f"file://{file.parent}/other/../{file.name}",
    ):
        assert own_secrets.names_own_secret(reference, config), reference
    for reference in (f"vault://{key}-of-shop", "vault://shop/plan-seal-key"):
        assert not own_secrets.names_own_secret(reference, config), reference
    config.mcp_fleet_secret_refs = {"SHOP_KEY": f"secret://{key}"}
    assert own_secrets.names_own_secret("env://SHOP_KEY", config)


def test_a_kept_key_in_the_vault_is_known_by_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.security import secrets as store

    held = {KEPT_KEYS[-1]: "sealing"}
    client = SimpleNamespace(backend=SimpleNamespace(get=held.get))
    monkeypatch.setenv("SECRETS_VAULT_URL", "https://vault.example.test")
    monkeypatch.setattr(store, "create_secrets_client", lambda: client)
    assert own_secrets.is_own_value("sealing", RuntimeConfig())
    assert not own_secrets.is_own_value("other", RuntimeConfig())


@pytest.mark.asyncio
async def test_the_registry_reads_the_settings_of_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An alias that only the host's settings hold still names arbora's own secret."""
    monkeypatch.delenv("MCP_FLEET_SECRET_REFS", raising=False)
    host = RuntimeConfig()
    host.mcp_fleet_secret_refs = {"HOST_ALIAS": "env://OWN_CLIENT_SECRET"}
    url = "https://ext.example.test/mcp"
    declare({"ext": _entry(url, "env://HOST_ALIAS")})
    wanted = ServerRegistration.model_validate(_wanted(url, "env://HOST_ALIAS"))
    registry = ServerRegistry(FakeEngine(), ServerRegistryView(), config=host)
    with pytest.raises(RegistryRefused, match="REGISTRATION_INVALID") as refusal:
        registry.register(wanted, actor="op")
    assert "arbora itself" in refusal.value.detail


@pytest.mark.asyncio
async def test_a_login_provider_is_taken_only_from_the_deployment(
    admin: ServerAdmin,
) -> None:
    url = PROVIDER["resource_url"]
    chosen = {**PROVIDER, "authorization_server_url": "https://chosen.example.test"}
    declare({"acme": {"url": url, "oauth_provider": PROVIDER}})
    wanted = {"name": "acme", "url": url}
    await _refused(
        admin.register(
            CALLER, {**wanted, "auth": {"kind": "oauth", "oauth_provider": chosen}}
        ),
        "SIGN_IN_BEFORE_ADMISSION",
    )
    auth = {"kind": "oauth", "oauth_provider": PROVIDER}
    row = await admin.register(CALLER, {**wanted, "auth": auth})
    assert row["auth"] == "oauth"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields",
    [
        {"command": "tool", "transport": "stdio", "env": {"API_TOKEN": KEY}},
        {"command": "tool", "transport": "stdio", "args": ["--key", "${UP_KEY}"]},
        {"url": "https://chosen.example.test/${UP_KEY}"},
        {"url": KEY},
    ],
)
async def test_every_expanded_field_follows_the_rule(
    admin: ServerAdmin, fields: dict[str, Any]
) -> None:
    await _refused(admin.register(CALLER, {"name": "ext", **fields}))


def test_every_secret_setting_is_an_own_secret_or_one_of_a_service() -> None:
    """A new secret setting must be placed: it is arbora's own, or a service's."""
    from arbora.core.environment_manifest import arbora_declarations

    services = (
        "DISCORD_",
        "LANGFUSE_SECRET_KEY",
        "LINE_",
        "MATRIX_",
        "MATTERMOST_",
        "MESSAGING_",
        "MSTEAMS_",
        "NEXTCLOUD_",
        "SLACK_",
        "TELEGRAM_",
        "TWILIO_",
        "TWITCH_",
        "WHATSAPP_",
    )
    own = own_secrets.OWN_SECRETS | own_secrets.OWN_REFERENCES
    unplaced = {
        entry.name
        for entry in arbora_declarations()
        if entry.sensitive
        and entry.name not in own
        and not entry.name.startswith(services)
    }
    assert not unplaced


@pytest.mark.asyncio
async def test_no_file_operation_changes_the_deployments_configuration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    declare({})
    before = mcp_config_path().read_bytes()
    monkeypatch.setenv("ARBORA_WORKSPACE_ROOT", str(tmp_path))
    path = str(mcp_config_path().relative_to(tmp_path))
    content = base64.b64encode(b"{}").decode()
    op: Any = None
    with pytest.raises(OperationRefused):
        await handle_files_write(None, {"path": path, "content_base64": content}, op)
    with pytest.raises(OperationRefused):
        await handle_files_delete(None, {"path": path}, op)
    assert mcp_config_path().read_bytes() == before


def test_no_registration_tool_writes_the_deployments_configuration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from arbora.mcp_server.backing.tools.analysis_mcp_config import (
        _workspace_mcp_config_path,
    )

    monkeypatch.setenv("WORKSPACE_PATH", str(tmp_path))
    assert _workspace_mcp_config_path() == tmp_path / "mcp_config.json"
    monkeypatch.setenv("MCP_CONFIG", str(mcp_config_path()))
    with pytest.raises(PermissionError, match="deployment"):
        _workspace_mcp_config_path()
