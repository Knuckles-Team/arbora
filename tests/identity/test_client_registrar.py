"""The registrar port and its RFC 7591 adapter (ARBORA-IDENTITY-R031.1, .2)."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from arbora.identity import client_contract as cc
from arbora.identity.client_registrar import (
    ClientRegistrar,
    DynamicRegistrationAdmin,
    RegistrarRefused,
    SecretsRegistrationStore,
    build_registrar,
)
from arbora.security.secrets import SecretsClient
from tests._support import FakeSecretsBackend
from tests.identity._registration_provider import INITIAL, ISSUER, RegistrationProvider
from tests.identity.test_client_contract import CONFIG


def _never_asked() -> ClientRegistrar:
    raise AssertionError("the realm admin is not reached on this path")


HOSTED = cc.ClientSpec(
    client_id="hosted-agent",
    name="Hosted agent",
    redirect_uris=("https://agent.vendor.example/callback",),
    default_scopes=("mcp-fleet",),
    public=False,
)


@pytest.mark.spec("ARBORA-IDENTITY-R031.1")
def test_dynamic_registration_adapter_creates_updates_and_never_logs_the_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    provider = RegistrationProvider()
    secrets = SecretsClient(backend=FakeSecretsBackend())
    store = SecretsRegistrationStore(secrets)
    adapter = DynamicRegistrationAdmin(
        f"{ISSUER}/register", INITIAL, store, provider.client()
    )
    caplog.set_level(logging.DEBUG)

    assert adapter.list_clients(HOSTED.client_id) == []
    adapter.create(adapter.representation(HOSTED))
    (found,) = adapter.list_clients(HOSTED.client_id)
    assert found["redirect_uris"] == list(HOSTED.redirect_uris)
    assert secrets.get("arbora/clients/hosted-agent/secret") == "secret-of-srv-1"

    moved = adapter.representation(
        replace(HOSTED, redirect_uris=("https://b.example/cb",))
    )
    assert adapter.differs(found, moved)
    adapter.update(adapter.registry_id(found), adapter.merged(found, moved))
    (after,) = adapter.list_clients(HOSTED.client_id)
    assert after["redirect_uris"] == ["https://b.example/cb"]
    assert "secret-of-srv-1" not in caplog.text

    adapter.delete(HOSTED.client_id)
    assert adapter.list_clients(HOSTED.client_id) == []


@pytest.mark.spec("ARBORA-IDENTITY-R031.1")
def test_unknown_registrar_and_missing_registration_endpoint_refuse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ARBORA_CLIENT_REGISTRAR", "ldap")
    with pytest.raises(RegistrarRefused) as unknown:
        build_registrar(
            CONFIG,
            realm_admin=_never_asked,
            resolve_secret=lambda ref: "x",
        )
    assert unknown.value.code == "CLIENT_REGISTRAR_UNKNOWN"

    monkeypatch.setenv("ARBORA_CLIENT_REGISTRAR", "dynamic_registration")
    monkeypatch.setenv("ARBORA_CLIENT_REGISTRATION_TOKEN_REF", "env://TOKEN")
    with pytest.raises(RegistrarRefused) as unsupported:
        build_registrar(
            CONFIG,
            realm_admin=_never_asked,
            resolve_secret=lambda ref: INITIAL,
            store=SecretsRegistrationStore(SecretsClient(backend=FakeSecretsBackend())),
            http_client=RegistrationProvider(supports_registration=False).client(),
        )
    assert unsupported.value.code == "CLIENT_REGISTRATION_UNSUPPORTED"


@pytest.mark.spec("ARBORA-IDENTITY-R031.2")
def test_only_the_realm_admin_adapter_builds_admin_paths() -> None:
    root = Path(cc.__file__).resolve().parents[1]
    spelled = sorted(
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if "/admin/realms" in path.read_text()
    )
    assert spelled == ["identity/client_registrar.py"]
