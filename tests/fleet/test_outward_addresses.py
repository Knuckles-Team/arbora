"""Where arbora calls out for somebody, the address is judged at the connection (R101.57)."""

from __future__ import annotations

import socket
from collections.abc import Callable
from typing import Any

import pytest
from scion_sdk.http.egress_policy import EgressPolicyError, PinnedEgressViolation

from arbora.a2a import push
from arbora.a2a.peer_transport import A2APeerTransport
from arbora.core.settings import RuntimeConfig
from arbora.fleet import client_toolsets, oauth_brokers
from arbora.messaging import media, memory_webhooks
from arbora.messaging.backends import slack
from arbora.messaging.models import MediaAttachment, MessagingConfig
from tests.fleet.test_reachable_address import connector as connector

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.57")
_NAME = "notes.example"


def _memory_webhook(url: str) -> None:
    memory_webhooks._http_post()("POST", url, {}, {"X-Arbora-Signature": "s"})


def _push(url: str) -> None:
    _post_of_the_worker()("POST", url, {}, {"Authorization": "Bearer s"})


def _post_of_the_worker() -> Callable[..., Any]:
    return push.PushDeliveryWorker(None, settings=push.PushSettings())._post


def _sign_in(url: str) -> None:
    with oauth_brokers._provider_client({}, RuntimeConfig()) as client:
        client.post(url, data={"refresh_token": "s"})


@pytest.mark.parametrize("send", [_memory_webhook, _push, _sign_in])
def test_a_name_that_leads_inside_at_the_connection_gets_nothing(
    connector: Any, monkeypatch: pytest.MonkeyPatch, send: Callable[[str], None]
) -> None:
    url = _named(connector, monkeypatch)
    with pytest.raises((EgressPolicyError, PinnedEgressViolation)):
        send(url)
    assert connector[1].requests == []


async def test_a_peer_hub_whose_name_leads_inside_gets_no_credential(
    connector: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    peer = {
        "endpoint": _named(connector, monkeypatch),
        "credential_ref": "openbao:kv/x",
    }
    transport = A2APeerTransport(resolve_credential=lambda _ref, _by: "s", attempts=1)
    with pytest.raises(Exception):  # noqa: B017 - only what was sent counts here
        await transport.forward(peer, [b"hello"], ["m1"])
    assert connector[1].requests == []


class _Proxied:
    """A TLS profile that sends everything through a proxy."""

    def __init__(self, proxy: str) -> None:
        self.proxy_url = proxy

    def httpx_kwargs(self) -> dict[str, Any]:
        return {"verify": True, "trust_env": False, "proxy": self.proxy_url}

    def cleanup(self) -> None:
        """Nothing is written."""


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest", "http://8.8.8.8/"])
@pytest.mark.parametrize("send", [_memory_webhook, _push])
def test_a_proxy_of_a_tls_profile_gets_no_request(
    connector: Any,
    monkeypatch: pytest.MonkeyPatch,
    send: Callable[[str], None],
    url: str,
) -> None:
    """A proxy dials for itself, so it would go round the check of the address."""
    monkeypatch.setattr(
        "scion_sdk.tls.resolve.resolve_tls_profile",
        lambda *_a, **_k: _Proxied(str(connector[0])),
    )
    with pytest.raises(EgressPolicyError, match="PROXY_NOT_ALLOWED"):
        send(url)
    assert connector[1].requests == []


def test_a_toolset_goes_through_no_proxy(connector: Any) -> None:
    with pytest.raises(EgressPolicyError, match="PROXY_NOT_ALLOWED"):
        client_toolsets._http_client_factory(_Proxied(str(connector[0])), 1.0, ())


async def test_an_attachment_is_not_read_from_an_address_inside(
    connector: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = MediaAttachment(
        url=_named(connector, monkeypatch), auth_header={"Authorization": "Bearer s"}
    )
    with pytest.raises(media.ModalityRefused):
        await media.fetch_attachment(file, 1024)
    assert connector[1].requests == []
    configured = file.model_copy(update={"of_the_operator": True})
    with pytest.raises(media.ModalityRefused):  # it is reached, and holds no file
        await media.fetch_attachment(configured, 1024)
    assert connector[1].requests


@pytest.mark.parametrize(
    ("url", "is_sent"),
    [
        ("https://files.slack.com/files-pri/T1/a.ogg", True),
        ("https://slack.com/files/a.ogg", True),
        ("http://files.slack.com/files-pri/T1/a.ogg", False),
        ("https://files.example/a.ogg", False),
        ("https://notslack.com/a.ogg", False),
        ("https://files.slack.com.example/a.ogg", False),
        ("https://files.example/?of=.slack.com", False),
    ],
)
def test_the_token_of_the_bot_goes_only_to_slack(url: str, is_sent: bool) -> None:
    """A person can add a file that lies elsewhere, under an address of their own."""
    message = {"files": [{"url_private": url, "mimetype": "audio/ogg"}]}
    [found] = slack._slack_attachments(message)
    assert "auth_header" not in found.model_fields_set
    sent = slack.SlackBackend(MessagingConfig(token="secret")).file_headers(found.url)
    assert ("secret" in str(sent)) is is_sent


def _named(connector: Any, monkeypatch: pytest.MonkeyPatch) -> str:
    """The address by a public name, which leads to this machine."""
    asked = socket.getaddrinfo
    leads = {_NAME: "127.0.0.1", _NAME.encode(): "127.0.0.1"}
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **k: asked(leads.get(host, host), *a, **k),
    )
    return str(connector[0]).replace("127.0.0.1", _NAME)
