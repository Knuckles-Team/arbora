"""Explicit no-auth composes the declared web UI read routes."""

import pytest

from arbora.identity.ports import IdentityUnavailable
from arbora.security import anonymous
from arbora.webui_host.session_boundary import identity_factory_kwargs


def _factory_with_policy(agent, *, auth_mode=None, anonymous_read_routes=frozenset()):
    pass


_DECLARED = frozenset({"/api/apps", "/api/apps/city/status"})


@pytest.mark.spec("ARBORA-IDENTITY-R004.7.3")
def test_none_mode_serves_shell_identity_and_app_reads():
    values = identity_factory_kwargs(
        "none",
        None,
        factory=_factory_with_policy,
        listener_host="127.0.0.1",
        read_routes=lambda: _DECLARED,
    )
    assert values == {"auth_mode": "none", "anonymous_read_routes": _DECLARED}
    assert (
        identity_factory_kwargs(
            "none",
            None,
            factory=_factory_with_policy,
            listener_host="localhost",
            read_routes=lambda: _DECLARED,
        )["anonymous_read_routes"]
        == _DECLARED
    )


@pytest.mark.spec("ARBORA-IDENTITY-R004.7.3")
def test_none_mode_refuses_a_public_listener_and_an_empty_declaration():
    with pytest.raises(IdentityUnavailable, match="loopback"):
        identity_factory_kwargs(
            "none",
            None,
            factory=_factory_with_policy,
            listener_host="0.0.0.0",
            read_routes=lambda: _DECLARED,
        )
    with pytest.raises(IdentityUnavailable, match="declares no anonymous read"):
        identity_factory_kwargs(
            "none",
            None,
            factory=_factory_with_policy,
            listener_host="127.0.0.1",
            read_routes=lambda: frozenset(),
        )

    def no_policy_factory(agent, *, auth_mode=None):
        pass

    with pytest.raises(IdentityUnavailable, match="cannot take"):
        identity_factory_kwargs(
            "none",
            None,
            factory=no_policy_factory,
            listener_host="127.0.0.1",
            read_routes=lambda: _DECLARED,
        )


@pytest.mark.parametrize("missing", ["", "hosts", "secret", "mode"])
@pytest.mark.spec("ARBORA-IDENTITY-R004.7.3")
def test_a_wide_page_needs_the_listed_hosts_and_the_local_secret(monkeypatch, missing):
    """The page leaves loopback under the conditions of every other door."""
    hosts = frozenset() if missing == "hosts" else frozenset({"localhost:8080"})
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", hosts)
    monkeypatch.setattr(anonymous, "_ACCESS", None if missing == "secret" else object())
    mode = "external" if missing == "mode" else "none"
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", mode)

    def made():
        return identity_factory_kwargs(
            "none",
            None,
            factory=_factory_with_policy,
            listener_host="0.0.0.0",
            read_routes=lambda: _DECLARED,
        )

    if missing:
        with pytest.raises(IdentityUnavailable, match="loopback"):
            made()
    else:
        assert made()["auth_mode"] == "none"


@pytest.mark.parametrize("mode", ["required", "oidc"])
@pytest.mark.spec("ARBORA-IDENTITY-R004.7.3")
def test_no_read_policy_in_any_other_mode(mode):
    values = identity_factory_kwargs(
        mode,
        None,
        factory=_factory_with_policy,
        listener_host="127.0.0.1",
        read_routes=lambda: _DECLARED,
    )
    assert "anonymous_read_routes" not in values
