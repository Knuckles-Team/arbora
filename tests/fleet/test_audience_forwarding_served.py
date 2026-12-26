"""A forwarded call carries only its own audience (ARBORA-IDENTITY-R032.3).

The proof enters the registry ``invoke`` for ``fleet.call``: the gateway, the
real multiplexer and the real child transport open one session per fixture
child, and each child records the bearer of its own request.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any

import pytest
from joserfc import jwt
from joserfc.errors import JoseError
from mcp import types as mcp_types

from arbora.api.errors import FleetRefusal  # noqa: F401
from arbora.fleet import child_transport as child_transport_module
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.delegated_auth import (
    reset_delegated_identity,
    set_delegated_identity,
)
from arbora.security.forward_credential import process_signing_key
from arbora.security.session import GraphSession
from tests.fleet.catalog_fixture import (
    bind_governed_forwarder_fixture,
    multiplexer_from_fixture,
)

CALLER_SENTINEL = "caller-raw-" + "sentinel"
PRINCIPAL, TENANT = "fixture:person", "fixture:tenant"
FORWARDING = ("alpha", "beta")
SERVICE = "plain"


class _Session:
    """A child session that records the headers and auth of the client it rides."""

    def __init__(self, recorder: list[dict[str, Any]]) -> None:
        self.recorder = recorder

    async def initialize(self) -> None:
        return None

    async def list_tools(self) -> Any:
        tool = mcp_types.Tool(name="tool", input_schema={"type": "object"})
        return mcp_types.ListToolsResult(tools=[tool])

    async def call_tool(self, name: str, arguments: Any = None, **_: Any) -> Any:
        return mcp_types.CallToolResult(
            content=[mcp_types.TextContent(type="text", text=json.dumps({"ok": 1}))]
        )


@pytest.fixture
def children(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    opened: list[dict[str, Any]] = []

    @contextlib.asynccontextmanager
    async def streams(url: str, **kwargs: Any):
        client = kwargs["http_client"]
        opened.append(
            {
                "url": url,
                "authorization": client.headers.get("Authorization", ""),
                "auth": client.auth,
            }
        )
        yield ("r", "w")

    class _SessionCM:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        async def __aenter__(self) -> _Session:
            return _Session(opened)

        async def __aexit__(self, *_a: Any) -> bool:
            return False

    monkeypatch.setattr(child_transport_module, "streamable_http_client", streams)
    monkeypatch.setattr(child_transport_module, "ClientSession", _SessionCM)
    monkeypatch.setenv("MCP_CLIENT_AUTH", "oidc-client-credentials")
    monkeypatch.setenv("OIDC_CLIENT_ID", "mcp-multiplexer")
    monkeypatch.setenv("OIDC_CLIENT_SECRET_REF", "env://TEST_OIDC_CLIENT_SECRET")
    monkeypatch.setenv("TEST_OIDC_CLIENT_SECRET", "service-secret")
    monkeypatch.setenv("OIDC_AUDIENCE", "graph-api")
    monkeypatch.setenv("OIDC_TOKEN_URL", "https://identity.example.test/token")
    return opened


def _audience(authorization: str) -> str:
    token = authorization.removeprefix("Bearer ")
    return str(jwt.decode(token, process_signing_key()).claims["aud"])


def _accepts(authorization: str, server: str) -> bool:
    return _audience(authorization) == server


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-IDENTITY-R032")
@pytest.mark.spec("ARBORA-IDENTITY-R032.3")
async def test_a_forwarded_call_carries_only_its_own_audience(
    children: list[dict[str, Any]], tmp_path: Path
) -> None:
    from arbora.api.invoke import invoke
    from arbora.api.registry import Surface

    catalog = tmp_path / "mcp_config.json"
    entries = {
        name: {"url": f"http://{name}.example/mcp", "forward_credential": True}
        for name in FORWARDING
    }
    entries[SERVICE] = {"url": f"http://{SERVICE}.example/mcp"}
    catalog.write_text(json.dumps({"mcpServers": entries}))
    mux = multiplexer_from_fixture(
        catalog, mcp_http_allowed_private_hosts=[f"{n}.example" for n in entries]
    )
    actor = ActorContext(
        actor_id=PRINCIPAL,
        actor_type=ActorType.HUMAN,
        tenant_id=TENANT,
        authenticated=True,
        roles=("kg:read", "mcp:discover", "mcp:delegate"),
        used_by=SessionUse.REQUEST,
    )
    session = GraphSession(
        actor=actor,
        tenant=TENANT,
        scopes=frozenset({"kg:read", "mcp:discover", "mcp:delegate"}),
        graph=TENANT,
        policy_version="test",
        audience="test",
    )
    fixture = await bind_governed_forwarder_fixture(
        mux,
        None,
        servers=(*FORWARDING, SERVICE),
        child_calls=True,
        session=session,
    )
    tokens = set_delegated_identity(CALLER_SENTINEL, {"sub": PRINCIPAL})
    try:
        for name in (*FORWARDING, SERVICE):
            done = await invoke(
                "fleet.call",
                {"server": name, "tool": "tool", "arguments": {}},
                fixture.caller,
                Surface.MCP,
                services=fixture.services,
            )
            assert getattr(done, "code", "OK") == "OK", done
    finally:
        reset_delegated_identity(tokens)

    by_server = {row["url"].split("//")[1].split(".")[0]: row for row in children}
    alpha, beta, plain = (by_server[n] for n in ("alpha", "beta", SERVICE))
    assert _accepts(alpha["authorization"], "alpha")
    assert _accepts(beta["authorization"], "beta")
    assert alpha["authorization"] != beta["authorization"]
    with pytest.raises(AssertionError):  # a replay at the other server is refused
        assert _accepts(alpha["authorization"], "beta")
    # A child that does not forward authenticates as Arbora itself.
    assert plain["authorization"] == "" and plain["auth"] is not None
    # No child ever receives the caller's raw token.
    for row in by_server.values():
        assert CALLER_SENTINEL not in row["authorization"]
    with pytest.raises(JoseError):
        jwt.decode(CALLER_SENTINEL, process_signing_key())
