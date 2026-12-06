"""A forwarded credential validates against the served keys (ARBORA-IDENTITY-R032.1)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from starlette.testclient import TestClient

from arbora.mcp_server import runtime
from arbora.mcp_server.host_context import build_host_context
from arbora.security.forward_credential import (
    FORWARD_JWKS_PATH,
    mint_forward_credential,
)
from arbora.security.request_identity import UNAUTHENTICATED_PATHS


@pytest.mark.spec("ARBORA-IDENTITY-R032")
@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_a_forwarded_credential_validates_against_the_served_jwks() -> None:
    host = build_host_context()
    _args, mcp, _middlewares = runtime._build_server(bootstrap=False, host=host)
    client = TestClient(mcp.http_app())

    served = client.get(FORWARD_JWKS_PATH)
    assert served.status_code == 200
    assert FORWARD_JWKS_PATH in UNAUTHENTICATED_PATHS
    keys = KeySet.import_key_set(served.json())

    actor = SimpleNamespace(actor_id="person-1", tenant_id="acme")
    credential = mint_forward_credential(
        actor, "server-a", "signed_assertion", config=host.config
    )
    decoded = jwt.decode(credential.token, keys)
    registry = jwt.JWTClaimsRegistry(aud={"essential": True, "value": "server-a"})
    registry.validate(decoded.claims)
    assert decoded.claims["sub"] == "person-1"
    other = jwt.JWTClaimsRegistry(aud={"essential": True, "value": "server-b"})
    with pytest.raises(JoseError):  # a replay at another audience is refused
        other.validate(decoded.claims)
