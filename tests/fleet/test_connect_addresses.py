"""Every request to a provider goes to a judged address (ARBORA-IDENTITY-R059.5)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from arbora.api.domain.fleet.account_contract import Ended
from arbora.core.settings import RuntimeConfig
from arbora.fleet.oauth_brokers import RemoteOAuthBrokers, chosen_store
from arbora.fleet.reachable_address import AddressRefused
from arbora.security import anonymous
from arbora.security.private_store import PrivateStore
from arbora.security.secrets import SecretsClient, SecretStoreUnanswered
from tests._support import FakeSecretsBackend
from tests.fleet._account_provider import Provider, served
from tests.fleet.test_connected_account_store import BACK, answer, person

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.5")


def _broker(resource: str, *hosts: str, config: Any = None) -> Any:
    store = SecretsClient(backend=FakeSecretsBackend())
    brokers = RemoteOAuthBrokers(config or RuntimeConfig(), lambda: store)
    about = {
        "provider_id": "notes",
        "resource_url": resource,
        "dynamic_client_registration": True,
    }
    entry = {"name": "notes", "oauth_provider": about, "allowed_private_hosts": hosts}
    return brokers.broker_for(entry)


@pytest.fixture
def provider() -> Iterator[Provider]:
    here = Provider()
    with served(here) as address:
        here.resource = f"{address}/mcp"
        yield here


def test_a_provider_on_a_private_address_needs_the_operators_word(
    provider: Provider,
) -> None:
    with pytest.raises(AddressRefused):
        _broker(provider.resource).begin(person(), BACK)
    assert not provider.asked


def test_a_named_address_is_asked_for_the_whole_way(provider: Provider) -> None:
    broker = _broker(provider.resource, "127.0.0.1")
    begun = broker.begin(person(), BACK)
    broker.finish(person(), answer(provider.signs_in(begun.address)), begun.cookie)
    [token] = provider.good
    headers, _ = broker.grant(person(), provider.resource)
    assert headers == {"Authorization": f"Bearer {token}"}
    assert broker.take_back(person()) == Ended(True, True)
    assert {path for path, _ in provider.asked} >= {"/register", "/token", "/revoke"}


def test_no_proxy_of_the_environment_gets_a_request(
    provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    broker = _broker(provider.resource, "127.0.0.1")
    assert broker.begin(person(), BACK).address.startswith(provider.issuer)


@contextmanager
def _sending_elsewhere(target: str) -> Iterator[tuple[str, list[str]]]:
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(307)
            self.send_header("location", target + self.path)
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            """Quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", asked
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_no_redirect_leads_to_another_address(provider: Provider) -> None:
    with _sending_elsewhere(provider.issuer) as (address, asked):
        with pytest.raises(RuntimeError):
            _broker(f"{address}/mcp", "127.0.0.1").begin(person(), BACK)
    assert asked and not provider.asked


@pytest.mark.spec("ARBORA-IDENTITY-R059.4")
def test_people_who_sign_in_need_a_real_secret_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The file of this computer is for the one person who works here without sign-in."""
    monkeypatch.delenv("SECRETS_VAULT_URL", raising=False)
    monkeypatch.setattr(anonymous, "enabled", lambda: False)
    with pytest.raises(SecretStoreUnanswered, match="SECRETS_VAULT_URL"):
        chosen_store()
    monkeypatch.setattr(anonymous, "enabled", lambda: True)
    assert isinstance(chosen_store(), PrivateStore)
