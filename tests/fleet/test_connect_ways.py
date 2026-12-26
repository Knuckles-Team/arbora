"""Whose code and whose token it is, when a server is not honest (ARBORA-IDENTITY-R059.1, .5)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from pydantic import ValidationError

from arbora.fleet.connect_machine import ConnectRefused, way_of
from arbora.fleet.remote_oauth_tokens import (
    OAuthDiscoveryError,
    ResourceRefused,
    covers,
)
from tests.fleet._account_provider import ISSUER, RESOURCE
from tests.fleet.test_connected_account_store import BACK, Setup, answer, person


@pytest.mark.spec("ARBORA-IDENTITY-R059.1")
def test_a_code_of_an_honest_provider_never_goes_to_another_login_server() -> None:
    """The other server sends the browser to the honest provider with arbora's client there."""
    honest, other = Setup(), Setup()
    other.provider.issuer = "https://other.example"
    for one in (honest, other):
        one.provider.names_itself = False
    known = dict(parse_qsl(urlsplit(honest.broker.begin(person(), BACK).address).query))
    begun = other.broker.begin(person(), BACK)
    asked = dict(parse_qsl(urlsplit(begun.address).query))
    assert asked["redirect_uri"] == f"{BACK}/{way_of('https://other.example')}"
    assert known["redirect_uri"] == f"{BACK}/{way_of(ISSUER)}"

    wanted = {k: known[k] for k in ("client_id", "redirect_uri", "resource")}
    turned = f"{ISSUER}/authorize?{urlencode({**asked, **wanted})}"
    back = answer(honest.provider.signs_in(turned))
    assert back.code
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        other.broker.finish(person(), back, begun.cookie)
    assert not other.provider.forms_at("/token")


@pytest.mark.parametrize("flag", ["enabled", "dynamic_client_registration"])
@pytest.mark.parametrize("said", ["true", "false", "no", 1])
@pytest.mark.spec("ARBORA-FLEET-R101.60")
def test_a_flag_of_a_provider_is_true_or_false_and_no_text(
    flag: str, said: object
) -> None:
    with pytest.raises(ValidationError, match=flag):
        Setup(**{flag: said})


@pytest.mark.spec("ARBORA-IDENTITY-R059.5")
@pytest.mark.parametrize(
    ("claimed", "taken"),
    [
        (RESOURCE, True),
        ("https://notes.example", True),
        ("https://notes.example/", True),
        ("https://NOTES.example:443/", True),
        ("https://notes.example/mcp/", True),
        ("https://notes.example/mc", False),
        ("https://notes.example/mcp/x", False),
        ("https://notes.example/mcp2", False),
        ("https://notes.example/files", False),
        ("https://bank.example/mcp", False),
        ("https://notes.example.evil.example/mcp", False),
        ("https://notes.example:8443/mcp", False),
        ("http://notes.example/mcp", False),
        ("https://a@notes.example/mcp", False),
        ("https://notes.example/?x=1", False),
        ("https://notes.example/#x", False),
        ("https://notes.example:x/", False),
        ("notes", False),
    ],
)
def test_the_metadata_has_to_be_about_this_very_server(
    claimed: str, taken: bool
) -> None:
    assert covers(claimed, RESOURCE) is taken
    setup = Setup()
    setup.provider.claims = claimed
    if taken:
        assert setup.broker.begin(person(), BACK).address
        return
    with pytest.raises(ResourceRefused, match="another resource"):
        setup.broker.begin(person(), BACK)
    assert not setup.provider.clients


def test_a_path_is_compared_by_its_whole_parts() -> None:
    address = "https://notes.example/a/b?tenant=1"
    held: dict[str, Any] = {
        "https://notes.example/a": True,
        "https://notes.example/a/b": True,
        "https://notes.example/a/b?tenant=1": True,
        "https://notes.example/a/b?tenant=2": False,
        "https://notes.example/a/../a": False,
    }
    assert {claimed: covers(claimed, address) for claimed in held} == held
    assert issubclass(ResourceRefused, OAuthDiscoveryError)
