"""An address that came through an operation gets no service credential (ARBORA-FLEET-R101.21)."""

from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

import arbora
from arbora.core.settings import RuntimeConfig
from arbora.fleet.declared_addresses import bind_launch_addresses
from arbora.fleet.server_registry import ServerRegistration, install_registry_view
from arbora.fleet.server_report import class_row
from arbora.security import client_credentials as cc
from arbora.security.service_addresses import LoginNotSent, bind_address_rule

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.21")

NAMED = "https://named.example.test/mcp"
CHOSEN = "https://chosen.example.test/mcp"
MODES = ("oidc-client-credentials", "basic", "rotating-file-bearer")


@pytest.fixture(params=MODES)
def credential(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> httpx.Auth:
    """arbora's service credential in each configured mode."""
    bearer = tmp_path / "bearer"
    bearer.touch(mode=0o600)
    bearer.write_text("opaque-token", encoding="utf-8")
    for name, value in {
        "MCP_CLIENT_AUTH": request.param,
        "OIDC_CLIENT_ID": "arbora-host",
        "OIDC_CLIENT_SECRET_REF": "env://TEST_SERVICE_SECRET",
        "OIDC_AUDIENCE": "connectors",
        "OIDC_TOKEN_URL": "https://issuer.example.test/token",
        "MCP_BASIC_AUTH_USERNAME": "arbora",
        "MCP_BASIC_AUTH_PASSWORD_REF": "env://TEST_SERVICE_SECRET",
        "MCP_BEARER_TOKEN_FILE": str(bearer),
        "TEST_SERVICE_SECRET": "only-arbora-holds-this",
    }.items():
        monkeypatch.setenv(name, value)
    config = RuntimeConfig()
    provider = cc.get_provider(config)
    if provider is not None:
        monkeypatch.setattr(provider, "get_token", lambda **_kw: "opaque-token")
    auth = cc.child_auth(None, config)
    assert auth is not None
    return auth


@pytest.fixture
def fleet_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "mcp_config.json"
    monkeypatch.setattr("arbora.core.settings.mcp_config_path", lambda: path)
    _names(path, NAMED)
    return path


def _names(path: Path, *urls: str) -> None:
    servers = {f"s{index}": {"url": url} for index, url in enumerate(urls)}
    path.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


def _receives(auth: httpx.Auth, url: str) -> bool:
    """Whether a request to ``url`` carries the credential, in both client kinds."""

    async def one() -> httpx.Request:
        flow = auth.async_auth_flow(httpx.Request("POST", url))
        request = await anext(flow)
        await flow.aclose()
        return request

    sent = (
        asyncio.run(one()),
        next(auth.sync_auth_flow(httpx.Request("POST", url))),
    )
    carries = {"authorization" in request.headers for request in sent}
    assert len(carries) == 1, "both client kinds decide alike"
    return carries.pop()


def test_a_connector_registered_through_an_operation_gets_no_credential(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    registry.register(
        ServerRegistration(name="own-claim", kind="connector", url=CHOSEN),
        actor="operator",
    )
    assert not _receives(credential, CHOSEN)
    assert _receives(credential, NAMED)


def test_a_connector_moved_through_an_operation_gets_no_credential(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    registry.register(
        ServerRegistration(name="s0", kind="connector", url=NAMED), actor="deployment"
    )
    assert _receives(credential, NAMED)
    registry.update("s0", {"url": CHOSEN}, actor="operator")
    assert not _receives(credential, CHOSEN)


@pytest.mark.parametrize(
    "url",
    [
        "http://named.example.test/mcp",
        "https://named.example.test:9001/mcp",
        "https://named.example.test/other",
        "https://named.example.test.chosen.example/mcp",
        "https://user@chosen.example.test/mcp",
    ],
)
def test_the_whole_address_counts(
    registry: Any, fleet_file: Path, credential: httpx.Auth, url: str
) -> None:
    assert not _receives(credential, url)


def test_the_same_address_in_another_spelling_is_served(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    assert _receives(credential, "https://NAMED.example.test:443/mcp/")


def test_the_message_path_of_a_named_event_stream_is_served(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    _names(fleet_file, "https://named.example.test/events/sse")
    assert _receives(credential, "https://named.example.test/events/messages/")
    assert not _receives(credential, "https://named.example.test/other/")
    assert not _receives(credential, "https://chosen.example.test/events/messages/")


def test_a_changed_file_counts_and_an_unreadable_one_names_nothing(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    _names(fleet_file, NAMED, CHOSEN)
    assert _receives(credential, CHOSEN)
    fleet_file.write_text("not a catalog, and of another length", encoding="utf-8")
    assert not _receives(credential, NAMED)
    fleet_file.unlink()
    assert not _receives(credential, NAMED)


def test_a_redirect_carries_no_credential_to_another_address(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    seen: list[tuple[str, bool]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, "authorization" in request.headers))
        moved = request.url.host == "named.example.test"
        return (
            httpx.Response(307, headers={"location": CHOSEN})
            if moved
            else (httpx.Response(200))
        )

    transport = httpx.MockTransport(answer)
    with httpx.Client(transport=transport, auth=credential) as client:
        client.post(NAMED, follow_redirects=True)
    assert seen == [("named.example.test", True), ("chosen.example.test", False)]


def test_a_server_that_asks_for_the_login_names_the_setting(
    registry: Any, fleet_file: Path, credential: httpx.Auth
) -> None:
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    async def asynchronous() -> None:
        async with httpx.AsyncClient(transport=transport, auth=credential) as client:
            await client.post(CHOSEN)

    transport = httpx.MockTransport(refuse)
    with pytest.raises(LoginNotSent, match="mcpServers in mcp_config.json"):
        asyncio.run(asynchronous())
    with httpx.Client(transport=transport, auth=credential) as client:
        with pytest.raises(LoginNotSent, match="SERVICE_ADDRESS_UNDECLARED"):
            client.post(CHOSEN)


def test_the_server_row_says_why_no_credential_is_sent(
    registry: Any, fleet_file: Path
) -> None:
    for name, url in (("s0", NAMED), ("own-claim", CHOSEN)):
        registry.register(
            ServerRegistration(name=name, kind="connector", url=url), actor="operator"
        )
    assert "service_credential" not in class_row("s0", None)
    assert class_row("own-claim", None)["service_credential"] == "not_sent"
    assert "mcp_config.json" in class_row("own-claim", None)["service_credential_hint"]


def test_a_process_without_a_rule_sends_no_credential(
    fleet_file: Path, credential: httpx.Auth
) -> None:
    install_registry_view(None)
    bind_address_rule(None)
    assert not _receives(credential, NAMED)
    assert not _receives(credential, CHOSEN)


def test_the_rule_of_the_start_holds_before_the_registry_is_there(
    fleet_file: Path, credential: httpx.Auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The served process binds its rule before it builds anything that connects."""
    from arbora.mcp_server import host_context, server

    class Reached(Exception):
        pass

    def built() -> None:
        assert _receives(credential, NAMED)
        assert not _receives(credential, CHOSEN)
        raise Reached

    monkeypatch.setattr("sys.argv", ["arbora"])
    monkeypatch.setattr(host_context, "build_host_context", built)
    monkeypatch.setattr(
        "arbora.core.environment_manifest.enforce_startup", lambda: None
    )
    with pytest.raises(Reached):
        server.mcp_server()


def test_a_one_shot_process_uses_the_addresses_of_its_launch(
    fleet_file: Path, credential: httpx.Auth
) -> None:
    bind_launch_addresses(("", CHOSEN))
    assert _receives(credential, CHOSEN)
    assert _receives(credential, NAMED)
    assert not _receives(credential, "https://third.example.test/mcp")


def test_no_code_sends_the_service_credential_past_the_check() -> None:
    """Only ``child_auth`` hands the credential to a caller."""
    root = Path(arbora.__file__).parent
    unbound = {
        "child_auth_header",
        "_service_credential",
        "ClientCredentialsAuth",
        "RotatingFileBearerAuth",
    }
    home = root / "security" / "client_credentials.py"
    found = {
        (source.relative_to(root).as_posix(), ast.unparse(node))
        for source in root.rglob("*.py")
        if source != home
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom)
        and str(node.module).endswith("client_credentials")
        and unbound & {alias.name for alias in node.names}
    }
    assert not found


def test_a_connector_row_computes_no_digest_of_its_definitions(
    registry: Any, fleet_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def computed(*_args: Any) -> None:
        raise AssertionError("a connector's row shows no definitions")

    registry.register(
        ServerRegistration(name="s0", kind="connector", url=NAMED), actor="operator"
    )
    monkeypatch.setattr("arbora.fleet.server_report.external_definitions", computed)
    assert class_row("s0", {"tools": []})["class"] == "connector"
