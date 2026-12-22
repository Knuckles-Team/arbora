"""Only a deployed connector's own short token names it (ARBORA-IDENTITY-R017.10)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.core.settings import RuntimeConfig
from arbora.security import connector_identity
from arbora.security.connector_identity import (
    CONNECTOR_IDENTITIES_FILE,
    ConnectorIdentityRefused,
    connector_identities,
)
from tests.identity._bearer_fixture import JWKS, mint

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R017.10")

ISSUER = "https://cluster.example.test"
AUDIENCE = "arbora-redeem"
SUBJECT = "system:serviceaccount:connectors:files"


def _declared(**changes: Any) -> dict[str, Any]:
    return {
        "issuers": [
            {"issuer": ISSUER, "jwks_uri": f"{ISSUER}/keys", "audience": AUDIENCE}
        ],
        "connectors": [
            {
                "issuer": ISSUER,
                "subject": SUBJECT,
                "tenant": "tenant-a",
                "connector": "files",
                "package": "files-connector",
                "url": "http://files.example.test/mcp",
            }
        ],
        **changes,
    }


def _load(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, declared: dict[str, Any]
) -> Any:
    path = tmp_path / "identities.json"
    path.write_text(json.dumps(declared))
    monkeypatch.setenv(CONNECTOR_IDENTITIES_FILE, str(path))
    return connector_identities(RuntimeConfig())


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    addresses: list[str] = []

    async def download(issuer: Any) -> Any:
        addresses.append(issuer.jwks_uri)
        return JWKS

    monkeypatch.setattr(connector_identity, "_download", download)
    return addresses


def _token(**changes: Any) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": [AUDIENCE],
        "sub": SUBJECT,
        "tenant_id": None,
        "client_id": None,
        "scope": None,
        "iat": now,
        "nbf": now,
        "exp": now + 600,
    }
    return mint(**{**claims, **changes})


@pytest.mark.asyncio
async def test_the_token_of_a_deployed_connector_names_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asked: list[str]
) -> None:
    identities = _load(monkeypatch, tmp_path, _declared())
    assert (await identities.verify(_token())).connector == "files"
    assert (await identities.verify(_token(aud=AUDIENCE))).connector == "files"
    assert asked == [f"{ISSUER}/keys"], "the keys come from the configured address"


@pytest.mark.asyncio
async def test_every_other_token_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asked: list[str]
) -> None:
    identities = _load(monkeypatch, tmp_path, _declared())
    now = int(time.time())
    refused = {
        "another workload": _token(sub="system:serviceaccount:connectors:other"),
        "the default workload": _token(sub="system:serviceaccount:connectors:default"),
        "a second audience": _token(aud=[AUDIENCE, "https://cluster.example.test"]),
        "another audience": _token(aud="arbora"),
        "expired": _token(iat=now - 900, nbf=now - 900, exp=now - 300),
        "eleven minutes": _token(exp=now + 660),
        "no issue time": _token(iat=None),
        "another issuer": _token(iss="https://other.example.test"),
        "a forged signature": mint(
            forged=True, iss=ISSUER, aud=AUDIENCE, sub=SUBJECT, iat=now, exp=now + 60
        ),
        "no token": "",
        "no jwt": "opaque",
    }
    for case, token in refused.items():
        with pytest.raises(ConnectorIdentityRefused) as error:
            await identities.verify(token)
        assert error.value.code == "UNAUTHENTICATED", case


@pytest.mark.asyncio
async def test_arboras_own_credential_names_no_connector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asked: list[str]
) -> None:
    """Also not when a deployment declares arbora's own subject by mistake."""
    own = {"client_id": "arbora-host", "client_secret_ref": "env://OWN_SECRET"}
    monkeypatch.setenv("KG_IDENTITY_OAUTH2", json.dumps(own))
    identities = _load(monkeypatch, tmp_path, _declared())
    with pytest.raises(ConnectorIdentityRefused) as error:
        await identities.verify(_token(azp="arbora-host"))
    assert error.value.code == "UNAUTHENTICATED"
    assert (await identities.verify(_token(azp="files"))).connector == "files"


@pytest.mark.asyncio
async def test_unreadable_keys_refuse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def broken(_issuer: Any) -> Any:
        raise ConnectionError("no answer")

    monkeypatch.setattr(connector_identity, "_download", broken)
    identities = _load(monkeypatch, tmp_path, _declared())
    with pytest.raises(ConnectorIdentityRefused) as error:
        await identities.verify(_token())
    assert error.value.code == "UNAVAILABLE"


def test_an_ambiguous_or_open_declaration_refuses_the_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (entry,) = _declared()["connectors"]
    (issuer,) = _declared()["issuers"]
    refused = {
        "one subject for two connectors": [entry, {**entry, "connector": "mail"}],
        "one connector with two subjects": [entry, {**entry, "subject": "other"}],
        "an unknown issuer": [{**entry, "issuer": "https://other.example.test"}],
        "no endpoint": [{**entry, "url": ""}],
        "two endpoints": [{**entry, "command": "files"}],
        "an unknown field": [{**entry, "scopes": ["kg:admin"]}],
    }
    for connectors in refused.values():
        with pytest.raises(ValidationError):
            _load(monkeypatch, tmp_path, _declared(connectors=connectors))
    with pytest.raises(ValidationError):
        _load(monkeypatch, tmp_path, _declared(issuers=[issuer, issuer]))
    plain = {**issuer, "jwks_uri": "http://cluster.example.test/keys"}
    with pytest.raises(ValidationError):
        _load(monkeypatch, tmp_path, _declared(issuers=[plain]))
    monkeypatch.setenv(CONNECTOR_IDENTITIES_FILE, str(tmp_path / "absent.json"))
    with pytest.raises(FileNotFoundError):
        connector_identities(RuntimeConfig())
    monkeypatch.delenv(CONNECTOR_IDENTITIES_FILE)
    assert connector_identities(RuntimeConfig()) is None
