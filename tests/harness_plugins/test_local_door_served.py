"""The stdio door runs as the principal the harness signed in with (ARBORA-HARNESS-PLUGINS-R016.3)."""

from __future__ import annotations

import http.server
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.harness_plugins.login import AuthRequired, Credential, TokenStore
from arbora.mcp_server import bootstrap
from arbora.security.key_cache import JwksCache

ISSUER = "http://127.0.0.1/arbora-stdio-test"
AUDIENCE = "arbora-stdio-test"


class Issuer:
    """A loopback JWKS endpoint and the RSA key that signs the stored access token."""

    def __init__(self) -> None:
        from joserfc.jwk import RSAKey

        self.key = RSAKey.generate_key(2048, parameters={"kid": "stdio-test"})
        body = json.dumps({"keys": [self.key.as_dict(is_private=False)]}).encode()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.jwks_uri = f"http://127.0.0.1:{self.server.server_address[1]}/jwks"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def token(self, subject: str, roles: tuple[str, ...]) -> str:
        from joserfc import jwt

        now = int(time.time())
        return jwt.encode(
            {"alg": "RS256", "typ": "at+jwt", "kid": "stdio-test"},
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": subject,
                "email": f"{subject}@stdio.example",
                "tenant_id": "stdio",
                "roles": list(roles),
                "scope": " ".join(roles),
                "iat": now,
                "nbf": now - 5,
                "exp": now + 3600,
                "jti": uuid.uuid4().hex,
            },
            self.key,
        )

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def issuer(monkeypatch: pytest.MonkeyPatch) -> Any:
    issuing = Issuer()
    monkeypatch.setenv("AUTH_JWT_JWKS_URI", issuing.jwks_uri)
    monkeypatch.setenv("AUTH_JWT_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("KG_POLICY_VERSION", "stdio-test-policy")
    yield issuing
    issuing.close()


@pytest.fixture
def store(home: Path, monkeypatch: pytest.MonkeyPatch) -> TokenStore:
    monkeypatch.setenv("ARBORA_PLUGIN_FILE_STORE", "1")
    monkeypatch.setenv("ARBORA_PLUGIN_HARNESS", "claude-code")
    return TokenStore()


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.3")
def test_stdio_session_runs_as_the_signed_in_principal_or_refuses(
    issuer: Issuer, store: TokenStore
) -> None:
    config = RuntimeConfig()
    keys = JwksCache(config)
    # No stored sign-in: a typed refusal, never the OS user.
    with pytest.raises(AuthRequired) as refused:
        bootstrap._mint_process_session("stdio", keys, config)
    assert refused.value.code == "AUTH_REQUIRED"
    # A stored sign-in: the session is that principal, with that principal's roles.
    store.save(
        Credential(
            harness="claude-code",
            base_url="https://door.example.test",
            token_endpoint="https://door.example.test/token",
            refresh_token="r",
            access_token=issuer.token("alice", ("reader",)),
            expires_at=time.time() + 3000,
        )
    )
    session = bootstrap._mint_process_session("stdio", keys, config)
    assert "alice" in repr(session)
    assert "reader" in repr(session) and "admin" not in repr(session)
