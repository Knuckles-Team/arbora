"""Sign-in through an identity provider at arbora's own callbacks (ARBORA-IDENTITY-R013.8).

The engine, arbora, its web interface, the OIDC client and the SAML reader are the real
ones. The provider is a small TLS server with a certificate made for the test.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import http.server
import json
import ssl
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import certifi
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.x509.oid import NameOID

from tests.identity._federated_fixture import request_of
from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_local_sign_in_real_boot import (
    PASSWORD,
    administer,
    installation,
    pytestmark,
)
from tests.test_real_boot import IDP_ID, ROLES

__all__ = ["pytestmark"]
SAML_ID, CLIENT = "saml-boot", "arbora-console"


def _certificate() -> tuple[str, str]:
    """A key and its self-signed certificate for ``localhost``, as PEM."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    start = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + dt.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return pem.decode(), made.public_bytes(serialization.Encoding.PEM).decode()


class Provider:
    """An OIDC provider for one person: discovery, code, token and keys over TLS."""

    def __init__(self, folder: Path) -> None:
        from joserfc.jwk import RSAKey

        self.key = RSAKey.generate_key(2048, parameters={"kid": "idp"})
        self.pem_key, self.certificate = _certificate()
        self.nonces: dict[str, str] = {}
        (folder / "tls.pem").write_text(self.pem_key + self.certificate)
        self.trust = folder / "trust.pem"
        self.trust.write_text(Path(certifi.where()).read_text() + self.certificate)
        provider = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self._answer(provider.document(self.path))

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                size = int(self.headers.get("Content-Length") or 0)
                form = parse_qs(self.rfile.read(size).decode())
                self._answer({"id_token": provider.id_token(form["code"][0])})

            def _answer(self, value: dict[str, Any]) -> None:
                body = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "tls.pem")
        self._server.socket = context.wrap_socket(self._server.socket, server_side=True)
        self.issuer = f"https://localhost:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def document(self, path: str) -> dict[str, Any]:
        if path == "/keys":
            return {"keys": [self.key.as_dict(is_private=False)]}
        return {
            "issuer": self.issuer,
            "authorization_endpoint": self.issuer + "/authorize",
            "token_endpoint": self.issuer + "/token",
            "jwks_uri": self.issuer + "/keys",
            "end_session_endpoint": self.issuer + "/logout",
        }

    def approve(self, location: str) -> dict[str, str]:
        """What the provider sends back after the person signed in there."""
        asked = parse_qs(urlsplit(location).query)
        self.nonces["code-1"] = asked["nonce"][0]
        return {"state": asked["state"][0], "code": "code-1"}

    def id_token(self, code: str) -> str:
        from joserfc import jwt

        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": CLIENT,
            "sub": "alice-oidc",
            "preferred_username": "alice",
            "roles": [ROLES[0]],
            "nonce": self.nonces.pop(code),
            "iat": now,
            "exp": now + 300,
        }
        return jwt.encode({"alg": "RS256", "kid": "idp"}, claims, self.key)

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def _register_saml(value: dict[str, Any]) -> None:
    """A second provider in the engine, beside the fixture's OIDC one."""
    rule = {
        "rule_id": "staff",
        "claim_path": "role",
        "match_kind": "equals",
        "value": "staff",
        "target": "role:caller",
    }
    provider = {
        "idp_id": SAML_ID,
        "kind": "saml",
        "display_name": SAML_ID,
        "enabled": True,
        "config_json": "{}",
        "secret_ref": None,
        "email_domains": [],
        "jit_policy": "create",
        "order": 1,
        "rules": [rule],
    }
    asyncio.run(administer(value, "idp", "upsert", provider, "done"))


def _saml_response(provider: Provider, acs: str, asked: str) -> str:
    """A response with one signed assertion for ``bob``, valid now."""
    import base64

    from lxml import etree
    from signxml import XMLSigner, methods

    from arbora.identity.saml_reader import SAML, SAMLP

    now = dt.datetime.now(dt.UTC)
    before, after = (
        (now + dt.timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ") for m in (-1, 5)
    )
    assertion = etree.fromstring(
        f"""<saml:Assertion xmlns:saml="{SAML}" ID="_one" Version="2.0">
<saml:Issuer>{provider.issuer}</saml:Issuer>
<saml:Subject><saml:NameID>bob-saml</saml:NameID>
<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
<saml:SubjectConfirmationData Recipient="{acs}" InResponseTo="{asked}"/></saml:SubjectConfirmation>
</saml:Subject>
<saml:Conditions NotBefore="{before}" NotOnOrAfter="{after}">
<saml:AudienceRestriction><saml:Audience>urn:arbora:sp</saml:Audience></saml:AudienceRestriction>
</saml:Conditions>
<saml:AttributeStatement><saml:Attribute Name="role">
<saml:AttributeValue>staff</saml:AttributeValue></saml:Attribute></saml:AttributeStatement>
</saml:Assertion>"""
    )
    signed = XMLSigner(
        method=methods.enveloped,
        signature_algorithm="rsa-sha256",
        digest_algorithm="sha256",
        c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#",
    ).sign(
        assertion,
        key=provider.pem_key.encode(),
        cert=provider.certificate,
        reference_uri="#_one",
    )
    root = etree.Element(f"{{{SAMLP}}}Response", nsmap={"samlp": SAMLP}, ID="_answer")
    root.append(signed)
    return base64.b64encode(etree.tostring(root)).decode()


def _identity_log(logs: Any) -> str:
    """Print what the server said about identity, without the rest of its log."""
    said = [line for line in logs().splitlines() if "arbora.identity" in line]
    print("\n".join(said[-40:]))
    return "see the printed log"


def _oidc(provider: Provider, browser: Any, logs: Any) -> httpx.Response:
    start = browser.send("GET", f"/auth/oidc/login?provider={IDP_ID}")
    assert start.status_code == 303, (start.text, _identity_log(logs))
    back = provider.approve(start.headers["location"])
    return browser.send("GET", "/auth/oidc/callback?" + urlencode(back))


def _an_answer_of_another_browser_is_refused(provider: Provider, browser: Any) -> None:
    starter, other = browser(), browser()
    start = starter.send("GET", f"/auth/oidc/login?provider={IDP_ID}")
    back = provider.approve(start.headers["location"])
    stolen = other.send("GET", "/auth/oidc/callback?" + urlencode(back))
    assert stolen.status_code == 401 and other.session()["authenticated"] is False


def _saml(provider: Provider, browser: Any, origin: str) -> httpx.Response:
    start = browser.send("GET", f"/auth/saml/login?provider={SAML_ID}")
    assert start.status_code == 303, start.text
    assert start.headers["location"].startswith(provider.issuer + "/sso?")
    asked = request_of(start.headers["location"])["ID"]
    form = {"SAMLResponse": _saml_response(provider, origin + "/auth/saml/acs", asked)}
    headers = {"Origin": provider.issuer}
    return browser.send("POST", "/auth/saml/acs", data=form, headers=headers)


def _provide(origin: str, provider: Provider) -> dict[str, str]:
    """The settings of an arbora with one OIDC and one SAML provider."""
    oidc = {
        "id": IDP_ID,
        "issuer": provider.issuer,
        "client_id": CLIENT,
        "secret_ref": "env://BOOT_OIDC_SECRET",
    }
    saml = {
        "id": SAML_ID,
        "entity_id": "urn:arbora:sp",
        "acs_url": origin + "/auth/saml/acs",
        "idp_certificate_ref": "env://BOOT_SAML_CERTIFICATE",
        "sso_url": provider.issuer + "/sso",
    }
    return {
        "ARBORA_IDENTITY_OIDC_PROVIDERS": json.dumps([oidc]),
        "ARBORA_IDENTITY_SAML_PROVIDERS": json.dumps([saml]),
        "BOOT_OIDC_SECRET": "made-for-this-boot",
        "BOOT_SAML_CERTIFICATE": provider.certificate,
        "SSL_CERT_FILE": str(provider.trust),
    }


def _claim_and_set_up(value: dict[str, Any], env: dict, provider: Provider) -> None:
    """From an unclaimed store to outside sign-in, with the documented commands."""
    code, out = run_command(env, "claim", "--username", "root", typed=PASSWORD)
    assert (code, out["detail"]["broker"]) == (0, "registered"), out
    scopes = ["identity:self", "kg:read", "mcp:discover"]
    role = {"role_id": "caller", "name": "caller", "scopes": scopes, "graph_grants": []}
    asyncio.run(administer(value, "access", "upsert_role", role, "done"))
    mapped = f"roles={ROLES[0]}=role:caller"
    code, out = run_command(
        env, "register-idp", "--idp-id", IDP_ID, "--issuer", provider.issuer,
        "--map", mapped,
    )  # fmt: skip
    assert code == 0, out
    _register_saml(value)
    public = ed25519.Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    key = {"algorithm": "EdDSA", "kid": "iss-boot", "public_key_hex": public.hex()}
    asyncio.run(administer(value, "token", "rotate_issuer_key", key, "issuer_keys"))
    linked = ("--provider", IDP_ID, "--subject", "break-glass-admin")
    code, out = run_command(env, "link-claim", *linked)
    assert code == 0, out
    code, out = run_command(env, "transition", "--to", "external")
    assert code == 0, out


def _repair(env: dict, provider: Provider, browser: Any, logs: Any) -> None:
    """A store claimed without the broker's entry: the log names the one command."""
    assert "arbora-identity register-broker" in logs()
    refused = _oidc(provider, browser(), logs)
    assert refused.status_code == 503, refused.text
    assert "IDENTITY_NOT_AUTHORIZED" in logs()
    for created in (True, False):
        code, out = run_command(env, "register-broker")
        assert (code, out["detail"]["created"]) == (0, created), out


def _signs_in_works_and_leaves(person: Any, answer: httpx.Response, logs: Any) -> Any:
    """Session, one request with it, sign-out; the old cookie opens nothing after it."""
    assert answer.status_code == 303, (answer.text, _identity_log(logs))
    assert person.session()["authenticated"] is True
    assert person.ask("agents.tasks.list") == 200, _identity_log(logs)
    kept = dict(person.cookies)
    left = person.sign_out()
    assert left.status_code in (200, 204), (left.text, _identity_log(logs))
    person.cookies = kept
    assert person.send("GET", "/auth/session").status_code == 401
    person.cookies = kept
    assert person.ask("agents.tasks.list") == 401
    return left


@pytest.mark.spec("ARBORA-IDENTITY-R013.8")
@pytest.mark.parametrize("claimed", [True, False], ids=["claimed", "fresh"])
def test_oidc_and_saml_sign_in_and_out(claimed: bool) -> None:
    with tempfile.TemporaryDirectory() as folder:
        provider = Provider(Path(folder))
        seen: dict[str, Any] = {}

        def prepare(value: dict[str, Any], origin: str) -> None:
            if claimed:
                _register_saml(value)
            seen.update(value, origin=origin)
            value["env"].update(_provide(origin, provider))

        try:
            with installation(claimed=claimed, prepare=prepare) as (
                stack,
                env,
                browser,
            ):
                logs = stack["logs"]
                if claimed:
                    _repair(env, provider, browser, logs)
                else:
                    _claim_and_set_up(seen, env, provider)
                _an_answer_of_another_browser_is_refused(provider, browser)
                person = browser()
                left = _signs_in_works_and_leaves(
                    person, _oidc(provider, person, logs), logs
                )
                url = urlsplit(left.json()["end_session_url"])
                assert url.path == "/logout" and "id_token_hint=" in url.query

                person = browser()
                saml = _saml(provider, person, seen["origin"])
                _signs_in_works_and_leaves(person, saml, logs)
        finally:
            provider.close()
