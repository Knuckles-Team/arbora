"""A small issuer on loopback: discovery, signing keys and a client-credentials endpoint."""

from __future__ import annotations

import base64
import http.server
import json
import threading
import time
from typing import Any
from urllib.parse import parse_qs

AUDIENCE = "broker-tests"
CLIENT, SECRET = "svc-broker", "synthetic-secret"  # sanitizer:ignore - synthetic


class TokenIssuer:
    """Answers token requests with ``claims``; can be stopped and started again."""

    def __init__(self) -> None:
        from joserfc.jwk import RSAKey

        self._key = RSAKey.generate_key(2048, parameters={"kid": "issuer-test"})
        self.requests: list[dict[str, list[str]]] = []
        self.key_reads = 0
        self.claims: dict[str, Any] = {}
        self.lifetime_s = 300
        self.delay_s = 0.0
        self._server: Any = None
        self.start(0)
        self.port = self.bound_port()
        self.url = f"http://127.0.0.1:{self.port}"

    def bound_port(self) -> int:
        return self._server.server_address[1]

    def start(self, port: int | None = None) -> None:
        issuer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self._answer(issuer.document(self.path))

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                known = f"{CLIENT}:{SECRET}".encode()
                basic = f"Basic {base64.b64encode(known).decode()}"
                if self.headers.get("Authorization") != basic:
                    self._answer({"error": "invalid_client"}, 401)
                    return
                self._answer(issuer.grant(parse_qs(body)))

            def _answer(self, document: dict[str, Any], status: int = 200) -> None:
                body = json.dumps(document).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        address = ("127.0.0.1", self.port if port is None else port)
        self._server = http.server.ThreadingHTTPServer(address, Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def document(self, path: str) -> dict[str, Any]:
        if path.endswith("/jwks"):
            self.key_reads += 1
            return {"keys": [self._key.as_dict(is_private=False)]}
        return {"issuer": self.url, "token_endpoint": f"{self.url}/token"}

    def grant(self, form: dict[str, list[str]]) -> dict[str, Any]:
        self.requests.append(form)
        time.sleep(self.delay_s)
        return {
            "access_token": self.token(),
            "token_type": "Bearer",
            "expires_in": self.lifetime_s,
        }

    def token(self) -> str:
        from joserfc import jwt

        now = int(time.time())
        claims = {
            "iss": self.url,
            "aud": AUDIENCE,
            "sub": "svc:broker",
            "tenant_id": "acme",
            "roles": ["identity:authenticate"],
            "scope": "identity:authenticate",
            "iat": now,
            "exp": now + self.lifetime_s,
            **self.claims,
        }
        return jwt.encode({"alg": "RS256", "kid": "issuer-test"}, claims, self._key)
