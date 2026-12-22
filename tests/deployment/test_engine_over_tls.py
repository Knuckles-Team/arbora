"""A separate engine is reached over an encrypted connection (ARBORA-DEPLOY-R018.1)."""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import os
import ssl
import subprocess
import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from arbora.mcp_server.composition import EngineEndpoint, parse_engine_endpoint
from tests.deployment.test_engine_time_limits import IMAGE, _pod, _settings
from tests.deployment.test_helm_extensions import _render

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R018.1")


def _authority_and_key(root: Path) -> tuple[Path, Path]:
    """A certificate for this host that is its own authority, and its key."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "engine test")])
    now = datetime.datetime.now(datetime.UTC)
    here = [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=2))
        .add_extension(x509.SubjectAlternativeName(here), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    pem, private = root / "tls.crt", root / "tls.key"
    pem.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    private.touch(mode=0o600)
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return pem, private


@pytest.fixture
def encrypted_engine(
    tmp_path: Path, free_port: Callable[[], int]
) -> Iterator[tuple[int, Path, str]]:
    """A real engine that speaks TLS only; its port, its authority and its secret."""
    from medulla.server_binary import resolve_server_binary

    pem, private = _authority_and_key(tmp_path)
    port, secret = free_port(), uuid.uuid4().hex
    # An engine without sign-in refuses TLS at its start, so this one has a key.
    argv = [resolve_server_binary(), "--tcp-only"]
    argv += ["--tcp-addr", f"127.0.0.1:{port}", "--idle-shutdown-secs", "600"]
    argv += ["--tcp-tls-cert", str(pem), "--tcp-tls-key", str(private)]
    argv += ["--persist-dir", str(tmp_path / "store")]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GRAPH_SERVICE_")}
    env |= {
        "GRAPH_SERVICE_AUTH_SECRET": secret,
        "MEDULLA_AUDIENCE": "arbora-test",
        "MEDULLA_TENANT": "tenant-test",
        "MEDULLA_POLICY_VERSION": "1",
        "MEDULLA_REQUIRE_OIDC": "false",
        "MEDULLA_SECURITY_STATE_DIR": str(tmp_path / "security"),
        "MEDULLA_SIGNER_KEYS_JSON": json.dumps(
            {"service:arbora-test": {"key": secret, "allowed_roles": []}}
        ),
    }
    with (tmp_path / "engine.log").open("wb") as log:
        process = subprocess.Popen(argv, stdout=log, stderr=log, env=env)  # noqa: S603
    try:
        yield port, pem, secret
    finally:
        process.terminate()
        process.wait(timeout=30)


async def _health(endpoint: EngineEndpoint, secret: str) -> Mapping[str, Any]:
    """The engine's health, asked by a signed call to the address as arbora reads it."""
    from medulla import MedullaClient

    subject = "service:arbora-test"
    client = await MedullaClient.connect(
        **endpoint.client_kwargs(),
        auth_secret=secret,
        verified_context={
            "principal": subject,
            "tenant": "tenant-test",
            "audience": "arbora-test",
            "agent_id": subject,
            "roles": [],
            "scopes": ["service:control"],
            "policy_version": "1",
            "delegation": [],
        },
        connect_timeout=5,
        timeout=5,
    )
    try:
        return await client.health()
    finally:
        await client.close()


async def _first_health(endpoint: EngineEndpoint, secret: str) -> Mapping[str, Any]:
    """The first health answer, while the engine still starts."""
    async with asyncio.timeout(60):
        while True:
            try:
                return await _health(endpoint, secret)
            except OSError:
                await asyncio.sleep(0.3)


@pytest.mark.real_boot
def test_a_tls_address_reaches_an_encrypted_engine_and_needs_its_authority(
    encrypted_engine: tuple[int, Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    port, authority, secret = encrypted_engine
    endpoint = parse_engine_endpoint(f"tls://127.0.0.1:{port}")
    monkeypatch.setenv("GRAPH_SERVICE_TLS_CA", str(authority))
    assert asyncio.run(_first_health(endpoint, secret))["version"]
    # The running engine is not trusted when nobody vouches for its certificate.
    monkeypatch.delenv("GRAPH_SERVICE_TLS_CA")
    with pytest.raises(ssl.SSLCertVerificationError):
        asyncio.run(_health(endpoint, secret))


def _reference(documents: list[dict[str, Any]]) -> tuple[str, dict[str, str], Any]:
    """The engine address, the settings and the mounted authority of arbora's pod."""
    settings = _settings(documents)
    volumes = {v["name"]: v for v in _pod(documents, "Deployment")["volumes"]}
    return settings["GRAPH_SERVICE_ENDPOINTS"], settings, volumes.get("engine-ca")


def test_the_chart_gives_a_separate_engine_an_address_that_arbora_takes(
    tmp_path: Path,
) -> None:
    values: dict[str, Any] = {"topology": "out-of-process-shared", "arbora": IMAGE}
    values["engine"] = {"tls": {"secretName": "fixture-engine-tls"}}
    address, settings, authority = _reference(_render(tmp_path, values))
    endpoint = parse_engine_endpoint(address)
    assert endpoint.kind == "tls"
    # arbora gets the authority of the certificate and never the engine's key.
    assert authority["secret"]["items"] == [{"key": "ca.crt", "path": "ca.crt"}]
    assert settings["GRAPH_SERVICE_TLS_CA"].endswith("/engine-ca/ca.crt")
