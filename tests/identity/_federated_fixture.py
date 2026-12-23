"""A structural double of the engine ``token`` and ``external_login`` shapes (PIN-LAG).

It holds what the engine holds: the sealed login state with its expiry on the engine
clock, the registered assertion ids and the opened sessions. Arbora holds none of it.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import re
import zlib
from collections.abc import Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from arbora.identity.browser_runtime import (
    BrowserAuthApplication,
    BrowserCallerResolver,
)
from arbora.identity.federated import (
    SAML_LOGIN,
    SIGN_IN_COOKIE,
    Federation,
    oidc_providers,
    saml_providers,
)
from tests.identity.test_browser_runtime import Authority
from tests.identity.test_modes_and_browser import ORIGIN

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
ISSUER = "https://idp.invalid/realm"
CLIENT_ID = "arbora-console"
OIDC_CONFIG = json.dumps(
    [
        {
            "id": "corp",
            "issuer": ISSUER,
            "client_id": CLIENT_ID,
            "secret_ref": "env://CORP_SECRET",
        }
    ]
)
SAML_CONFIG = json.dumps(
    [
        {
            "id": "saml1",
            "entity_id": "urn:arbora:sp",
            "acs_url": ORIGIN + "/auth/saml/acs",
            "idp_certificate_ref": "env://SAML_CERT",
            "sso_url": "https://idp.invalid/sso?tenant=1",
        }
    ]
)
SECRETS = {
    "env://CORP_SECRET": "client-secret",
    "env://SAML_CERT": "-----BEGIN CERTIFICATE-----",
}


class Engine:
    """Login state, assertion ids and sessions, with expiry on its own clock."""

    def __init__(self) -> None:
        self.now_ms = 0
        self.states: dict[str, dict[str, Any]] = {}
        self.assertions: dict[str, int] = {}
        self.logins: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []
        #: The nonce each sign-in sent, by its verifier; the provider returns it.
        self.nonces: dict[str, str] = {}
        self.login_outcome = "ok"

    def _hold(self, body: dict[str, Any]) -> None:
        from medulla import EngineResponseError

        # The engine's own rule for a token that the caller made.
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,512}", body["state"]):
            raise EngineResponseError("IDENTITY_INVALID")
        assert body["ttl_ms"] <= 600_000
        self.states[body["state"]] = {**body, "expires": self.now_ms + body["ttl_ms"]}
        self.nonces[body["pkce_verifier"]] = body["nonce"]

    async def send(self, client: Any, req: Any, graph: str) -> Any:
        from medulla import EngineResponseError

        family, op, body = req["op"]["family"], req["op"]["op"], req["op"]["request"]
        self.calls.append((family, op))
        kind: str = "done"
        value: Any = {"changed": True}
        if op == "register_login_state":
            self._hold(body)
        elif op == "consume_login_state":
            held = self.states.pop(body["state"], None)
            if held is None or held["expires"] <= self.now_ms:
                raise EngineResponseError("IDENTITY_TOKEN_SPENT")
            kind = "login_state"
            value = {"nonce": held["nonce"], "pkce_verifier": held["pkce_verifier"]}
        elif op == "register_assertion":
            if body["assertion_id"] in self.assertions:
                raise EngineResponseError("IDENTITY_REPLAY")
            self.assertions[body["assertion_id"]] = body["not_on_or_after_ms"]
        elif op == "external_login":
            self.logins.append(body)
            kind, value = "authenticate", {"outcome": self.login_outcome}
        return SimpleNamespace(payload={"kind": kind, "value": value})


class Reader:
    """A scripted SAML reader: it returns what the test put under the response text."""

    def __init__(self) -> None:
        self.responses: dict[str, Any] = {}
        self.valid = True
        self.verified = 0

    def read(self, response_b64: str) -> Any:
        if response_b64 not in self.responses:
            raise ValueError("not a SAML response")
        return self.responses[response_b64]

    def verify(self, assertion: Any, idp_certificate_pem: str) -> bool:
        self.verified += 1
        assert "BEGIN CERTIFICATE" in idp_certificate_pem
        return self.valid


class Issuer:
    async def issue(self, credential: str) -> str:
        return "fixture-jwt"


class Transport:
    """The provider: endpoints and the code exchange, over the engine's registered nonce."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.claims: dict[str, Any] = {}
        self.exchanged: list[dict[str, Any]] = []
        self.refuse = False

    async def authorization_endpoint(self, issuer: str) -> str:
        return ISSUER + "/authorize"

    async def end_session_endpoint(self, issuer: str) -> str | None:
        return ISSUER + "/logout"

    async def exchange(self, issuer: str, **kwargs: Any) -> Any:
        self.exchanged.append(kwargs)
        if self.refuse:
            raise PermissionError("the provider refused the code")
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "exp": NOW.timestamp() + 300,
            "nonce": self.engine.nonces[kwargs["verifier"]],
            "sub": "alice-subject",
            "preferred_username": "alice",
            "groups": ["staff"],
            "tenant_id": "acme",
            **self.claims,
        }
        return SimpleNamespace(id_token="signed.id.token", claims=claims)


@pytest.fixture(name="world")
def fed_world(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The served auth app with every engine shape present (the structural double)."""
    return _world(monkeypatch)


@pytest.fixture(name="readerless")
def fed_readerless(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Every engine shape present, but no SAML reader installed."""
    return _world(monkeypatch, reader=None)


def _world(monkeypatch: pytest.MonkeyPatch, reader: Any = ...) -> SimpleNamespace:
    from medulla.generated import security

    engine = Engine()
    transport = Transport(engine)
    reader = Reader() if reader is ... else reader
    audit: list[Mapping[str, str]] = []
    monkeypatch.setattr(security, "send_identity", engine.send)
    monkeypatch.setattr(security, "decode_identity", lambda response: None)
    federation = Federation(
        object(),
        "fixture-graph",
        ORIGIN,
        tenant="acme",
        oidc=oidc_providers(OIDC_CONFIG),
        saml=saml_providers(SAML_CONFIG),
        transport=transport,
        saml_reader=reader,
        resolve=SECRETS.get,
        clock=lambda: NOW,
        audit=audit.append,
    )
    authority = Authority()
    app = BrowserAuthApplication(
        object(),
        authority,
        graph="fixture-graph",
        origin=ORIGIN,
        issuer=Issuer(),
        caller=BrowserCallerResolver(
            authority, authority.verify, graph="fixture-graph"
        ),
        audit=audit.append,
        federation=federation,
    )
    return SimpleNamespace(
        app=app,
        engine=engine,
        transport=transport,
        reader=reader,
        audit=audit,
        federation=federation,
        started={},
    )


def _starts(world: SimpleNamespace) -> str:
    return "; ".join(f"{name}={value}" for name, value in world.started.items())


def _held(*cookies: str) -> list[tuple[bytes, bytes]]:
    return [(b"cookie", held.encode()) for held in cookies if held]


def get(
    world: SimpleNamespace, path: str, query: dict[str, str], cookies: str = ""
) -> Any:
    """One top-level GET navigation; answers ``(status, headers, body)``."""
    headers = [(b"host", b"console.invalid"), *_held(cookies, _starts(world))]
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": urlencode(query).encode(),
        "scheme": "https",
        "headers": headers,
    }
    return _run(world, scope, b"")


def post_form(world: SimpleNamespace, path: str, form: dict[str, str]) -> Any:
    """An IdP's cross-site form post: its own origin, no CSRF token."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": b"",
        "scheme": "https",
        "headers": [
            (b"host", b"console.invalid"),
            (b"origin", b"https://idp.invalid"),
            (b"content-type", b"application/x-www-form-urlencoded"),
            (b"cookie", _starts(world).encode()),
        ],
    }
    return _run(world, scope, urlencode(form).encode())


def post_json(world: SimpleNamespace, path: str, cookies: str) -> Any:
    from tests.identity.test_browser_runtime import auth_scope

    scope = auth_scope()
    scope["path"] = path
    scope["headers"].append((b"cookie", cookies.encode()))
    from arbora.identity.browser import csrf_token_for
    from tests.identity.test_modes_and_browser import TOKEN

    scope["headers"].append((b"x-csrf-token", csrf_token_for(TOKEN).encode()))
    return _run(world, scope, b"{}")


def _keep_start(world: SimpleNamespace, headers: list[tuple[bytes, bytes]]) -> None:
    """The one browser of this world keeps each cookie until it is taken back."""
    for name, value in headers:
        if name == b"set-cookie" and value.startswith(SIGN_IN_COOKIE.encode()):
            cookie, _, held = value.decode().split(";")[0].partition("=")
            world.started.pop(cookie, None)
            world.started |= {cookie: held} if held else {}


def _run(world: SimpleNamespace, scope: dict[str, Any], body: bytes) -> Any:
    messages: list[Any] = []

    async def receive() -> Any:
        return {"type": "http.request", "body": body}

    async def send(message: Any) -> None:
        messages.append(message)

    asyncio.run(world.app(scope, receive, send))
    start = messages[0]
    _keep_start(world, start["headers"])
    data = b"".join(m.get("body", b"") for m in messages[1:])
    return (
        start["status"],
        [(k.decode(), v.decode()) for k, v in start["headers"]],
        data,
    )


def cookie_values(headers: list[tuple[str, str]]) -> list[str]:
    """The cookies an answer sets, without the one that marks a started sign-in."""
    values = [value for name, value in headers if name.lower() == "set-cookie"]
    return list(itertools.filterfalse(lambda v: v.startswith(SIGN_IN_COOKIE), values))


def ask_saml(world: SimpleNamespace) -> str:
    """Start a SAML sign-in; the id of the request the provider gets."""
    status, headers, _ = get(world, SAML_LOGIN, {"provider": "saml1"})
    assert status == 303
    return request_of(dict(headers)["location"])["ID"]


def request_of(location: str) -> dict[str, str]:
    """The fields of the sign-in request in a provider's address."""
    from lxml import etree

    packed = parse_qs(urlsplit(location).query)["SAMLRequest"][0]
    request = etree.fromstring(zlib.decompress(base64.b64decode(packed), wbits=-15))
    return {str(name): str(value) for name, value in request.attrib.items()}
