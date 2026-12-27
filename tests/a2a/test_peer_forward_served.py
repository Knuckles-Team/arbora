"""Arbora forwards a message to another arbora over real HTTP (ARBORA-A2A-R024).

The peer is a booted server with the real engine and a stub model. The forward goes
through the A2A client of the SDK, so the test holds that client and the served A2A
door to one protocol.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest

from arbora.a2a.peer_transport import A2APeerTransport
from tests.test_real_boot import (
    pytestmark,  # noqa: F401 -- the module's heavy-boot marks
    stack,  # noqa: F401
)
from tests.test_real_boot_second_try import _agents_published

PEER = {"endpoint": "https://peer.example.test/a2a", "credential_ref": "env://PEER"}


class _ToServer(httpx.AsyncBaseTransport):
    """Carry each request for the peer's public name to the server; keep its body.

    The client refuses a loopback address, which is right for a peer.
    """

    def __init__(self, base_url: str) -> None:
        self._base = httpx.URL(base_url)
        self._inner = httpx.AsyncHTTPTransport()
        self.calls: list[dict[str, Any]] = []
        self.answers: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(json.loads(request.content))
        request.url = request.url.copy_with(
            scheme=self._base.scheme, host=self._base.host, port=self._base.port
        )
        request.headers["Host"] = self._base.netloc.decode()
        response = await self._inner.handle_async_request(request)
        self.answers.append((await response.aread()).decode()[:600])
        return response


@pytest.mark.spec("ARBORA-A2A-R024", "ARBORA-A2A-R022.3")
def test_a_forwarded_message_returns_the_reply_of_the_peer(
    stack: dict[str, Any],  # noqa: F811
) -> None:
    _agents_published(stack)
    server = _ToServer(stack["base_url"])
    peer = A2APeerTransport(
        resolve_credential=lambda _reference, _by: stack["token"],
        inner=server,
        timeout_s=180.0,
    )
    message_id = str(uuid.uuid4())
    try:
        [reply] = asyncio.run(
            peer.forward(PEER, [b"a message from another hub"], [message_id])
        )
    except Exception as refused:
        raise AssertionError(f"{server.calls}\n{server.answers}") from refused
    assert "example.org/arbora-boot" in reply.decode()

    methods = [call["method"] for call in server.calls]
    # One message starts one run on the peer, and the send does not wait for it.
    assert methods.count("message/send") == 1
    assert server.calls[0]["params"]["message"]["messageId"] == message_id
    assert server.calls[0]["params"]["configuration"] == {"blocking": False}
    assert set(methods[1:]) == {"tasks/get"}
