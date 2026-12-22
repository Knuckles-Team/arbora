"""A separate engine is reached over an encrypted connection (ARBORA-DEPLOY-R018.1)."""

from __future__ import annotations

import datetime
import ipaddress
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.mcp_server.composition import (
    EngineEndpoint,
    parse_engine_endpoint,
    probe_engine,
)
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
) -> Iterator[tuple[int, Path]]:
    """A real engine that speaks TLS only; its port and its authority."""
    from medulla.server_binary import resolve_server_binary

    pem, private = _authority_and_key(tmp_path)
    port = free_port()
    argv = [resolve_server_binary(), "--auth-mode", "none", "--tcp-only"]
    argv += ["--tcp-addr", f"127.0.0.1:{port}", "--idle-shutdown-secs", "600"]
    argv += ["--tcp-tls-cert", str(pem), "--tcp-tls-key", str(private)]
    argv += ["--persist-dir", str(tmp_path / "store")]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GRAPH_SERVICE_")}
    with (tmp_path / "engine.log").open("wb") as log:
        process = subprocess.Popen(argv, stdout=log, stderr=log, env=env)  # noqa: S603
    try:
        yield port, pem
    finally:
        process.terminate()
        process.wait(timeout=30)


def _answers(endpoint: EngineEndpoint, log: Path) -> str:
    """The version from the engine's health answer, once it runs."""
    deadline = time.monotonic() + 60
    while (probe := probe_engine(endpoint, 2)).version is None:
        assert time.monotonic() < deadline, log.read_text(errors="replace")[-2000:]
        time.sleep(0.3)
    return probe.version


@pytest.mark.real_boot
def test_a_tls_address_reaches_an_encrypted_engine_and_needs_its_authority(
    encrypted_engine: tuple[int, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    port, authority = encrypted_engine
    endpoint = parse_engine_endpoint(f"tls://127.0.0.1:{port}")
    monkeypatch.setenv("GRAPH_SERVICE_TLS_CA", str(authority))
    assert _answers(endpoint, tmp_path / "engine.log")
    # A certificate that nobody vouches for is not accepted.
    monkeypatch.delenv("GRAPH_SERVICE_TLS_CA")
    assert probe_engine(endpoint, 2).version is None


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
