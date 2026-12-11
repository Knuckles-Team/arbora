"""Protected-resource metadata (ARBORA-IDENTITY-R030.3, ARBORA-IDENTITY-R030.3.1)."""

from __future__ import annotations

import argparse
from typing import Any

import pytest

from arbora.identity.ports import native_signin_scopes
from arbora.mcp_server.backing.server_auth import _wrap_with_resource_metadata


@pytest.mark.spec("ARBORA-IDENTITY-R030.3")
def test_unauthenticated_request_points_at_metadata() -> None:
    from fastmcp.server.auth import StaticTokenVerifier
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    verifier = StaticTokenVerifier(tokens={})
    args = argparse.Namespace(public_base_url="https://arbora.example.test")
    provider = _wrap_with_resource_metadata(
        verifier, args, ["https://issuer.example.test/realms/arbora"]
    )
    routes = provider.get_routes("/mcp")
    paths = {getattr(route, "path", "") for route in routes}
    assert "/.well-known/oauth-protected-resource/mcp" in paths
    app = Starlette(routes=routes)
    document = TestClient(app).get("/.well-known/oauth-protected-resource/mcp").json()
    assert document["authorization_servers"] == [
        "https://issuer.example.test/realms/arbora"
    ]
    assert set(native_signin_scopes()) <= set(document["scopes_supported"])


# --------------------------------------------------------------------------- #
# ARBORA-IDENTITY-R030.3.1: the operation API publishes its own metadata
# --------------------------------------------------------------------------- #


def _served_door(monkeypatch: pytest.MonkeyPatch, base_url: str | None) -> Any:
    """The served root app over the real operation API application.

    The authenticator refuses every request, so the only answers under test
    are the metadata document and the ``401`` challenge.
    """
    from types import SimpleNamespace

    from fastapi import FastAPI

    from arbora.api.http.app import create_api_application
    from arbora.api.http.auth import HTTPAuthenticationError
    from arbora.api.http.resource_metadata import protected_resource_metadata_route
    from arbora.api.ops.registry_factory import get_registry
    from arbora.core.settings import RuntimeConfig

    if base_url is None:
        monkeypatch.delenv("MCP_PUBLIC_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("MCP_PUBLIC_BASE_URL", base_url)
    monkeypatch.setenv("AUTH_JWT_ISSUER", "https://issuer.example.test/realms/arbora")
    config = RuntimeConfig()
    registry = get_registry()

    class _Refusing:
        async def authenticate(self, _request: Any) -> Any:
            raise HTTPAuthenticationError("Verified bearer required")

        def is_console_request(self, _request: Any, _caller: Any) -> bool:
            return False

    async def _deny(_op: Any, _caller: Any) -> bool:
        return False

    async def _never_invoke(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the unauthenticated request never reaches invoke")

    api = create_api_application(
        services=SimpleNamespace(registry=registry),
        visibility=_deny,
        authenticator=_Refusing(),
        invoke=_never_invoke,
        config=config,
    )
    root = FastAPI()
    root.mount("/api/v1", api)
    root.router.routes.append(
        protected_resource_metadata_route(
            config=config, registry_digest=registry.digest
        )
    )
    return root


@pytest.mark.spec("ARBORA-IDENTITY-R030.3.1")
def test_operation_api_publishes_metadata_and_challenge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from starlette.testclient import TestClient

    from arbora.api.http.resource_metadata import RESOURCE_METADATA_PATH

    app = _served_door(monkeypatch, "https://door.example.test")
    client = TestClient(app)

    # The document is public, answers at the well-known path of the resource,
    # and holds no tenant or principal data.
    answered = client.get(RESOURCE_METADATA_PATH)
    assert answered.status_code == 200
    assert answered.headers["cache-control"] == "max-age=300"
    document = answered.json()
    assert set(document) == {
        "resource",
        "authorization_servers",
        "scopes_supported",
        "bearer_methods_supported",
    }
    assert document["resource"] == "https://door.example.test/api/v1"
    assert document["authorization_servers"] == [
        "https://issuer.example.test/realms/arbora"
    ]
    assert set(native_signin_scopes()) <= set(document["scopes_supported"])
    assert document["bearer_methods_supported"] == ["header"]

    # Every 401 from the API carries the challenge naming the document.
    refused = client.post("/api/v1/ops/agents.tasks.list", json={})
    assert refused.status_code == 401
    assert refused.headers["www-authenticate"] == (
        f'Bearer resource_metadata="https://door.example.test{RESOURCE_METADATA_PATH}"'
    )
    assert refused.json()["error"]["code"] == "UNAUTHENTICATED"

    # With no public base URL configured the route answers 404 with the
    # NOT_FOUND envelope and the challenge stays the bare Bearer of RFC 6750.
    bare = TestClient(_served_door(monkeypatch, None))
    absent = bare.get(RESOURCE_METADATA_PATH)
    assert absent.status_code == 404
    assert absent.json()["error"]["code"] == "NOT_FOUND"
    bare_refused = bare.post("/api/v1/ops/agents.tasks.list", json={})
    assert bare_refused.status_code == 401
    assert bare_refused.headers["www-authenticate"] == "Bearer"
