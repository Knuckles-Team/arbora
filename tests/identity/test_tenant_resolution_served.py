"""A group-derived tenant reaches the actor and a refusal is a 403 with its code (ARBORA-IDENTITY-R033.3)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from starlette.requests import Request

from arbora.api.http.auth import (
    HTTPAuthenticationError,
    verified_bearer_session_for_request,
)
from arbora.api.http.routes import error_response
from arbora.core.settings import RuntimeConfig
from arbora.security.key_cache import JwksCache
from tests.identity._bearer_fixture import AUDIENCE, ISSUER, JWKS, JWKS_URI, NOW, mint

RULES = json.dumps(
    [
        {"kind": "group_prefix", "value": "tenant:"},
        {"kind": "claim", "value": "org"},
    ]
)


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(
        "arbora.security.settings.security_settings",
        lambda _config: SimpleNamespace(
            auth_jwt_issuer=ISSUER,
            auth_jwt_audience=AUDIENCE,
            auth_jwt_jwks_uri=JWKS_URI,
            auth_jwt_algorithms=["RS256"],
            identity_group_capability_map={},
            kg_policy_version="p1",
            mcp_jwt_audience="",
            kg_identity_oauth2=None,
        ),
    )

    async def fetch(_keys: JwksCache, _uri: str) -> dict[str, Any]:
        return JWKS  # type: ignore[return-value]

    monkeypatch.setattr("arbora.security.auth.fetch_jwks", fetch)
    monkeypatch.setattr("time.time", lambda: NOW)
    monkeypatch.setenv("ARBORA_TENANT_RULES", RULES)

    def call(**claims: Any) -> Any:
        request = SimpleNamespace(
            scope={
                "headers": [
                    (
                        b"authorization",
                        f"Bearer {mint(tenant_id=None, **claims)}".encode(),
                    )
                ]
            }
        )
        return asyncio.run(
            verified_bearer_session_for_request(
                JwksCache(RuntimeConfig()), cast(Request, request)
            )
        )

    return call


@pytest.mark.spec("ARBORA-IDENTITY-R033.3")
@pytest.mark.spec("ARBORA-IDENTITY-R033")
def test_a_group_derived_tenant_reaches_the_engine_actor(served: Any) -> None:
    session = served(groups=["tenant:acme", "ops"])
    assert session.tenant == "acme"

    with pytest.raises(HTTPAuthenticationError) as none:
        served(groups=["ops"])
    assert none.value.code == "TENANT_UNRESOLVED"

    with pytest.raises(HTTPAuthenticationError) as ambiguous:
        served(groups=["tenant:acme"], org="other")
    assert ambiguous.value.code == "TENANT_AMBIGUOUS"

    for refusal in (none.value, ambiguous.value):
        response = error_response(refusal.code, digest="d", op="graph.query")
        assert response.status_code == 403
        assert json.loads(bytes(response.body))["error"]["code"] == refusal.code
