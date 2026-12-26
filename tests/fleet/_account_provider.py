"""A provider of accounts for tests: discovery, sign-in, rotating refresh tokens, revocation.

One object answers both ways: as an ``httpx`` transport inside a test, and behind a real
listener (:func:`served`) for a real boot. It is as strict as a careful provider: a code and
a refresh token work once, the redirect address and PKCE have to fit, and an old refresh
token that comes a second time ends the whole grant.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx

ISSUER = "https://login.example"
RESOURCE = "https://notes.example/mcp"


def back_from(address: str) -> dict[str, str]:
    """What arbora's page takes out of the address to which the provider sent the browser."""
    parts = urlsplit(address)
    return {**dict(parse_qsl(parts.query)), "way": parts.path.rpartition("/")[2]}


def _nothing() -> None:
    """Nothing happens elsewhere."""


@dataclass
class Provider:
    """What the provider remembers, and how it answers next."""

    issuer: str = ISSUER
    #: What the metadata, the list of the resource and the answer add to that name.
    ends: dict[str, str] = field(default_factory=dict)
    resource: str = RESOURCE
    #: A login server that the resource names before this one, from some moment on.
    listed_first: str = ""
    #: The answer names the issuer, and the metadata says so.
    names_itself: bool = True
    #: What the answer of the sign-in says instead of the issuer.
    other_issuer: str = ""
    lifetime: int | None = 3_600
    gives_refresh: bool = True
    #: The status with which the token endpoint answers nothing; 0 is a cut line.
    token_fault: int | None = None
    refuses_renewal: bool = False
    #: A revocation ends this very token only, and no other one of the same grant.
    forgets_one: bool = False
    grants: str = ""
    #: What the metadata says the sign-in is for, when that is not the server itself.
    claims: str = ""
    codes: dict[str, dict[str, str]] = field(default_factory=dict)
    clients: dict[str, list[str]] = field(default_factory=dict)
    refresh: dict[str, str] = field(default_factory=dict)
    good: set[str] = field(default_factory=set)
    #: Every request as ``(path, form)``.
    asked: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    #: Whose each token is; two people have two grants.
    owners: dict[str, str] = field(default_factory=dict)
    #: What happens elsewhere, once, while this path is asked.
    meanwhile: dict[str, Callable[[], object]] = field(default_factory=dict)
    count: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    # -- In the browser of the person ------------------------------------------

    def signs_in(self, address: str, *, declines: bool = False, who: str = "") -> str:
        """The person says yes or no at ``address``; where the browser goes then."""
        asked = dict(parse_qsl(urlsplit(address).query))
        assert asked["code_challenge_method"] == "S256" and asked["state"]
        assert asked["redirect_uri"] in self.clients[asked["client_id"]]
        back = {"state": asked["state"]}
        if declines:
            back["error"] = "access_denied"
        else:
            back["code"] = self._new("code")
            self.codes[back["code"]] = {**asked, "who": who}
        if self.names_itself:
            back["iss"] = self.other_issuer or self._named("answer")
        return f"{asked['redirect_uri']}?{urlencode(back)}"

    def _named(self, place: str) -> str:
        return self.issuer + self.ends.get(place, "")

    def _new(self, kind: str) -> str:
        with self.lock:
            self.count += 1
            return f"{kind}-{self.count}"

    # -- Its endpoints -----------------------------------------------------------

    def answer(self, path: str, form: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.asked.append((path, form))
        self.meanwhile.pop(path, _nothing)()
        known = {
            "/register": self._register,
            "/token": self._token,
            "/revoke": self._revoke,
        }
        if path in known:
            return known[path](form)
        if path.startswith("/.well-known/oauth-protected-resource"):
            servers = [*filter(None, (self.listed_first,)), self._named("list")]
            named = {"": self.resource}.get(self.claims, self.claims)
            return 200, {"resource": named, "authorization_servers": servers}
        if path.startswith("/.well-known/oauth-authorization-server"):
            return 200, self._metadata()
        return 404, {}

    def _metadata(self) -> dict[str, Any]:
        at = self.issuer
        return {
            "issuer": self._named("metadata"),
            "authorization_endpoint": f"{at}/authorize",
            "token_endpoint": f"{at}/token",
            "registration_endpoint": f"{at}/register",
            "revocation_endpoint": f"{at}/revoke",
            "code_challenge_methods_supported": ["S256"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "authorization_response_iss_parameter_supported": self.names_itself,
        }

    def _register(self, form: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        name = self._new("client")
        self.clients[name] = form["redirect_uris"]
        return 201, {"client_id": name}

    def _revoke(self, form: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        {True: self._end_token, False: self._end_grant_of}[self.forgets_one](
            form["token"]
        )
        return 200, {}

    def _end_token(self, token: str) -> None:
        self.good.discard(token)
        self.refresh.pop(token, None)

    def _end_grant_of(self, token: str) -> None:
        self._end_grant(self.owners.get(token, ""))

    def _end_grant(self, who: str) -> None:
        """Take back every token of this person, and of nobody else."""
        for token in [*self.good, *self.refresh]:
            if self.owners[token] == who:
                self.good.discard(token)
                self.refresh.pop(token, None)

    def _token(self, form: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if self.token_fault is not None:
            return self.token_fault, {}
        who = {
            "authorization_code": self._takes_code,
            "refresh_token": self._takes_refresh,
        }[form["grant_type"]](form)
        if who is None:
            return 400, {"error": "invalid_grant"}
        return self._given(form, who)

    def _takes_code(self, form: dict[str, Any]) -> str | None:
        """Whose grant it is; ``None`` for a code that does not fit."""
        asked = self.codes.pop(form["code"], None)
        if asked is None:
            return None
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        same = ("client_id", "redirect_uri", "resource")
        fits = asked["code_challenge"] == challenge and all(
            asked[name] == form[name] for name in same
        )
        return asked["who"] if fits else None

    def _takes_refresh(self, form: dict[str, Any]) -> str | None:
        who = self.owners.get(form["refresh_token"], "")
        with self.lock:
            owner = self.refresh.pop(form["refresh_token"], None)
        if owner is None:
            # Used twice: somebody stole it, so nobody keeps the grant.
            self._end_grant(who)
        taken = owner == form["client_id"] and not self.refuses_renewal
        return who if taken else None

    def _given(self, form: dict[str, Any], who: str) -> tuple[int, dict[str, Any]]:
        token = self._new("access")
        self.good = {t for t in self.good if self.owners[t] != who} | {token}
        self.owners[token] = who
        given: dict[str, Any] = {"access_token": token, "token_type": "Bearer"}
        if self.lifetime is not None:
            given["expires_in"] = self.lifetime
        if self.gives_refresh:
            given["refresh_token"] = self._new("refresh")
            self.refresh[given["refresh_token"]] = form["client_id"]
            self.owners[given["refresh_token"]] = who
        if self.grants:
            given["scope"] = self.grants
        return 200, given

    # -- Inside a test ------------------------------------------------------------

    def _over_httpx(self, request: httpx.Request) -> httpx.Response:
        if self.token_fault == 0 and request.url.path == "/token":
            raise httpx.ReadError("the line is cut")
        status, body = self.answer(request.url.path, _form(request.content))
        return httpx.Response(status, json=body)

    @contextmanager
    def client(self) -> Iterator[httpx.Client]:
        with httpx.Client(transport=httpx.MockTransport(self._over_httpx)) as client:
            yield client

    def forms_at(self, path: str) -> list[dict[str, str]]:
        """What this endpoint was sent, in order."""
        return [form for at, form in self.asked if at == path]

    def renewals(self) -> int:
        """How often a renewal was asked for."""
        kinds = [
            form.get("grant_type") for path, form in self.asked if path == "/token"
        ]
        return kinds.count("refresh_token")


def _form(body: bytes) -> dict[str, Any]:
    text = body.decode()
    return json.loads(text) if text.startswith("{") else dict(parse_qsl(text))


@contextmanager
def served(provider: Provider) -> Iterator[str]:
    """``provider`` behind a real listener on this computer; its address."""

    class Handler(BaseHTTPRequestHandler):
        def _answers(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            form = _form(self.rfile.read(length))
            status, body = provider.answer(urlsplit(self.path).path, form)
            sent = json.dumps(body).encode()
            self.send_response(status or 502)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(sent)))
            self.end_headers()
            self.wfile.write(sent)

        do_GET = do_POST = _answers

        def log_message(self, format: str, *args: Any) -> None:
            """Quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    provider.issuer = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield provider.issuer
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
