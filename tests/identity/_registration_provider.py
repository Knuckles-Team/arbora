"""A local RFC 7591/7592 provider: discovery, registration and client management."""

from __future__ import annotations

import json
from typing import Any

import httpx

INITIAL = "initial-access-token"
ISSUER = "https://idp.example"


class RegistrationProvider:
    """Serves discovery and the registration endpoints from memory; records calls."""

    def __init__(self, *, supports_registration: bool = True) -> None:
        self.supports = supports_registration
        self.clients: dict[str, dict[str, Any]] = {}
        self.tokens: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.calls.append((method, path))
        if path == "/.well-known/openid-configuration":
            body: dict[str, Any] = {"issuer": ISSUER}
            if self.supports:
                body["registration_endpoint"] = f"{ISSUER}/register"
            return httpx.Response(200, json=body)
        auth = request.headers.get("Authorization", "")
        if path == "/register" and method == "POST":
            return self._register(auth, json.loads(request.content))
        return self._manage(auth, method, path, request)

    def _register(self, auth: str, body: dict[str, Any]) -> httpx.Response:
        if auth != f"Bearer {INITIAL}":
            return httpx.Response(401)
        issued = f"srv-{len(self.clients) + 1}"
        token = f"reg-token-{issued}"
        self.tokens[issued] = token
        self.clients[issued] = {**body, "client_id": issued}
        reply = {
            **self.clients[issued],
            "registration_access_token": token,
            "registration_client_uri": f"{ISSUER}/register/{issued}",
        }
        if body.get("token_endpoint_auth_method") != "none":
            reply["client_secret"] = f"secret-of-{issued}"
        return httpx.Response(201, json=reply)

    def _manage(
        self, auth: str, method: str, path: str, request: httpx.Request
    ) -> httpx.Response:
        issued = path.rsplit("/", 1)[-1]
        if issued not in self.clients:
            return httpx.Response(404)
        if auth != f"Bearer {self.tokens[issued]}":
            return httpx.Response(401)
        if method == "PUT":
            self.clients[issued] = json.loads(request.content)
        if method == "DELETE":
            del self.clients[issued]
            return httpx.Response(204)
        return httpx.Response(200, json=self.clients[issued])
