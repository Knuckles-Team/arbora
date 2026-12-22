"""No-auth Arbora admits its own page and no other (ARBORA-IDENTITY-R004.3.3)."""

from __future__ import annotations

import asyncio
import socket
import urllib.error
import urllib.request
from argparse import Namespace
from collections.abc import Iterator
from threading import Thread
from time import monotonic, sleep
from typing import Any

import pytest
import uvicorn

from arbora.core.settings import RuntimeConfig
from arbora.security import anonymous
from arbora.security.key_cache import JwksCache
from arbora.security.request_identity import ActorIdentityMiddleware
from arbora.security.signed_ingress import SignedIngressSlot

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.3.3")

PORT = 8100
HOST = f"127.0.0.1:{PORT}"
PAGE = f"http://{HOST}"


@pytest.fixture(autouse=True)
def local_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", None)
    monkeypatch.setenv("ARBORA_AUTH_MODE", "none")
    for name in (
        "AUTH_JWT_JWKS_URI",
        "AUTH_JWT_ISSUER",
        "AUTH_JWT_AUDIENCE",
        "KG_AUTH_TOKEN_REF",
        "KG_IDENTITY_OAUTH2",
        "GRAPH_SERVICE_AUTH_SECRET",
        "MEDULLA_SIGNER_KEYS_JSON",
    ):
        monkeypatch.delenv(name, raising=False)
    anonymous.validate_startup(
        Namespace(host="127.0.0.1", auth_type="none"), RuntimeConfig()
    )


def _scope(
    *headers: tuple[str, str],
    host: str = HOST,
    server: tuple[str, int] | None = ("127.0.0.1", PORT),
    kind: str = "http",
    scheme: str = "http",
) -> dict[str, Any]:
    return {
        "type": kind,
        "scheme": scheme,
        "method": "GET",
        "path": "/assets/index.js",
        "client": ("127.0.0.1", 50000),
        "server": server,
        "headers": [
            (name.encode(), value.encode())
            for name, value in (("host", host), *headers)
        ],
    }


@pytest.mark.parametrize("name", ["127.0.0.1", "[::1]", "localhost"])
@pytest.mark.parametrize("site", ["same-origin", "none", None])
def test_the_page_of_the_listener_is_admitted(name: str, site: str | None) -> None:
    authority = f"{name}:{PORT}"
    headers = [("origin", f"http://{authority}")]
    if site:
        headers.append(("sec-fetch-site", site))
    anonymous.validate_request(_scope(*headers, host=authority))


def test_a_default_port_is_absent_from_host_and_origin() -> None:
    page = ("origin", "http://localhost")
    anonymous.validate_request(_scope(page, host="localhost", server=("127.0.0.1", 80)))
    with pytest.raises(PermissionError, match="not this listener"):
        anonymous.validate_request(_scope(page, host="localhost"))


@pytest.mark.parametrize(
    "origins",
    [
        pytest.param([f"http://localhost:{PORT}"], id="other-loopback-name"),
        pytest.param([f"http://127.0.0.1:{PORT + 1}"], id="other-port"),
        pytest.param(["http://127.0.0.1"], id="no-port"),
        pytest.param([f"https://{HOST}"], id="other-scheme"),
        pytest.param(["http://elsewhere.example"], id="foreign"),
        pytest.param([f"{PAGE}/"], id="with-path"),
        pytest.param([f"{PAGE}.elsewhere.example"], id="prefix"),
        pytest.param(["null"], id="null"),
        pytest.param([""], id="empty"),
        pytest.param([PAGE, PAGE], id="doubled"),
        pytest.param([PAGE, "http://elsewhere.example"], id="two-origins"),
        pytest.param([f"{PAGE}, {PAGE}"], id="joined"),
    ],
)
def test_any_other_origin_is_refused(origins: list[str]) -> None:
    with pytest.raises(PermissionError, match="Origin"):
        anonymous.validate_request(_scope(*(("origin", value) for value in origins)))


@pytest.mark.parametrize(
    "host",
    [
        pytest.param(f"rebound.example:{PORT}", id="foreign-name-on-loopback"),
        pytest.param(f"127.0.0.1:{PORT + 1}", id="port-that-is-not-open"),
        pytest.param("127.0.0.1", id="port-missing"),
        pytest.param(f"127.0.0.2:{PORT}", id="another-loopback-address"),
        pytest.param(f"LOCALHOST:{PORT}", id="another-spelling"),
    ],
)
def test_the_host_is_proved_before_the_origin(host: str) -> None:
    """After DNS rebinding a foreign page has an Origin equal to its Host."""
    with pytest.raises(PermissionError, match="Host"):
        anonymous.validate_request(_scope(("origin", f"http://{host}"), host=host))


@pytest.mark.parametrize("server", [None, ("192.0.2.1", PORT), ("127.0.0.1", 9)])
def test_a_page_needs_the_loopback_listener_of_its_host(
    server: tuple[str, int] | None,
) -> None:
    with pytest.raises(PermissionError, match="not this listener"):
        anonymous.validate_request(_scope(("origin", PAGE), server=server))


@pytest.mark.parametrize(
    "sites", [["cross-site"], ["same-site"], [""], ["same-origin", "same-origin"]]
)
@pytest.mark.parametrize("origin", [PAGE, None])
def test_a_request_of_another_site_is_refused(
    sites: list[str], origin: str | None
) -> None:
    """A script tag of another site sends no Origin, but names its site."""
    headers = [("sec-fetch-site", site) for site in sites]
    if origin:
        headers.append(("origin", origin))
    with pytest.raises(PermissionError, match="cross-site"):
        anonymous.validate_request(_scope(*headers))


@pytest.mark.parametrize("name", ["cookie", "authorization"])
def test_the_own_page_still_brings_no_credential(name: str) -> None:
    with pytest.raises(PermissionError, match="credentials"):
        anonymous.validate_request(_scope(("origin", PAGE), (name, "a=b")))


def test_no_page_is_admitted_outside_no_auth_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "external")
    with pytest.raises(PermissionError, match="not configured"):
        anonymous.validate_request(_scope(("origin", PAGE)))


async def _connect(app: Any, *headers: tuple[str, str]) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(_scope(*headers, kind="websocket", scheme="ws"), receive, send)
    return sent


def test_a_websocket_takes_the_same_check() -> None:
    async def accept(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "websocket.accept"})

    guarded = ActorIdentityMiddleware(
        accept, JwksCache(RuntimeConfig()), SignedIngressSlot()
    )
    accepted = [{"type": "websocket.accept"}]
    refused = [{"type": "websocket.close", "code": 4403}]
    assert asyncio.run(_connect(guarded, ("origin", PAGE))) == accepted
    for header in (
        ("origin", "http://elsewhere.example"),
        ("origin", "null"),
        ("sec-fetch-site", "cross-site"),
        ("cookie", "a=b"),
    ):
        assert asyncio.run(_connect(guarded, header)) == refused


@pytest.fixture
def listener() -> Iterator[int]:
    """A real server, so the port that is compared is the one of the open socket."""

    async def app(scope: Any, receive: Any, send: Any) -> None:
        status = 200
        try:
            anonymous.validate_request(scope)
        except PermissionError:
            status = 403
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    with socket.socket() as bound:
        bound.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [bound]}, daemon=True)
        thread.start()
        deadline = monotonic() + 30
        while not server.started and monotonic() < deadline:
            sleep(0.01)
        yield int(bound.getsockname()[1])
        server.should_exit = True
        thread.join(30)


def test_the_open_socket_decides_the_port_and_no_cors_header_is_sent(
    listener: int,
) -> None:
    page = f"http://127.0.0.1:{listener}"

    def status(origin: str, **headers: str) -> int:
        request = urllib.request.Request(page, headers={"Origin": origin, **headers})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                names = {name.lower() for name in reply.headers}
                assert not any(n.startswith("access-control-") for n in names)
                return int(reply.status)
        except urllib.error.HTTPError as refused:
            return refused.code

    assert status(page) == 200
    assert status("http://elsewhere.example") == 403
    # The Host a caller sends never replaces the port that is really open.
    assert status("http://127.0.0.1:1", Host="127.0.0.1:1") == 403
