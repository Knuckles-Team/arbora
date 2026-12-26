"""A provider that sends one byte per second keeps nobody waiting (ARBORA-IDENTITY-R059.7)."""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace

import httpx
import pytest

from arbora.fleet.account_machine import AccountState
from arbora.fleet.remote_oauth_tokens import token_request
from arbora.fleet.time_limit import ProviderTooSlow, one_exchange
from tests.fleet._account_provider import Provider, served
from tests.fleet.test_connect_addresses import _broker
from tests.fleet.test_connected_account_store import BACK, answer, person

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.7")

_HEAD = (
    b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: 500\r\n\r\n"
)


@contextlib.contextmanager
def _dripping(at_once: bytes) -> Iterator[SimpleNamespace]:
    """A server that says ``at_once`` and then one byte per second."""
    seen = SimpleNamespace(address="", closed=threading.Event())
    listener = socket.create_server(("127.0.0.1", 0))
    seen.address = f"http://127.0.0.1:{listener.getsockname()[1]}"

    def serve() -> None:
        line, _ = listener.accept()
        with line, contextlib.suppress(OSError):
            line.recv(65_536)
            line.sendall(at_once)
            line.settimeout(1)
            while True:
                line.sendall(b"x")
                with contextlib.suppress(TimeoutError):
                    if line.recv(1) == b"":
                        break
        seen.closed.set()

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield seen
    finally:
        listener.close()


@pytest.mark.parametrize("at_once", [b"HTTP/1.1 200 OK\r\nx-long: ", _HEAD])
def test_the_deadline_closes_the_connection_in_the_middle_of_an_answer(
    at_once: bytes,
) -> None:
    began = time.monotonic()
    with _dripping(at_once) as server, httpx.Client(timeout=10) as client:
        with pytest.raises(ProviderTooSlow), one_exchange(1.5) as exchange:
            client.event_hooks = {"request": [exchange.before]}
            token_request(client, f"{server.address}/token", {"grant_type": "x"})
        assert 1.5 <= time.monotonic() - began < 3
        assert server.closed.wait(3), "the server sees that nobody reads"
        # Nothing goes out after the deadline.
        with pytest.raises(ProviderTooSlow):
            client.get(server.address)


def test_an_exchange_in_its_time_ends_as_it_is() -> None:
    with one_exchange(20) as exchange:
        assert not exchange.over
    with pytest.raises(LookupError), one_exchange(20):
        raise LookupError


def test_a_renewal_that_drips_ends_before_its_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Provider(lifetime=30)
    with served(provider) as address, _dripping(_HEAD) as slow:
        provider.resource = f"{address}/mcp"
        broker = _broker(provider.resource, "127.0.0.1")
        begun = broker.begin(person(), BACK)
        broker.finish(person(), answer(provider.signs_in(begun.address)), begun.cookie)
        [first] = provider.good
        usual, broker._within_s = provider._metadata, 1.5
        monkeypatch.setattr(
            provider,
            "_metadata",
            lambda: {**usual(), "token_endpoint": slow.address},
        )
        began = time.monotonic()
        headers, _ = broker.grant(person(), provider.resource)
        assert headers == {"Authorization": f"Bearer {first}"}, "it is still good"
        assert time.monotonic() - began < 4
        assert broker.standing(person()) is AccountState.RENEWING
        assert slow.closed.wait(3)
