"""arbora's own outbound credential is refused at every door (ARBORA-IDENTITY-R017.9).

arbora uses that credential toward connectors only. The check inside the pod carries a
proof beside it.
"""

from __future__ import annotations

import ast
import asyncio
import json
import time
from collections.abc import Callable, Coroutine
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.requests import Request

import arbora
from arbora.api.http.auth import (
    AmbientHTTPAuthenticator,
    HTTPAuthenticationError,
    _verify_bearer_headers,
    verified_bearer_session_for_request,
    verify_local_bearer_request,
)
from arbora.core.settings import RuntimeConfig
from arbora.security.key_cache import JwksCache
from arbora.security.own_process import (
    PROOF_HEADER,
    PROOF_LIFETIME_SECONDS,
    own_process,
)
from arbora.security.service_addresses import bind_address_rule
from tests.identity._bearer_fixture import AUDIENCE, ISSUER, JWKS, JWKS_URI, mint

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R017.9")

CLIENT = "arbora-host"
SUBJECT = "0b9d1c52-service"
DOOR = "door.example.test"
PATH = "/mcp"

Headers = list[tuple[str, str]]
Door = Callable[[JwksCache, Headers], Coroutine[Any, Any, bool]]


def _raw(headers: Headers) -> list[tuple[bytes, bytes]]:
    return [(name.encode(), value.encode()) for name, value in headers]


def _scope(headers: Headers) -> dict[str, Any]:
    return {"method": "POST", "path": PATH, "headers": _raw(headers)}


async def _operations_door(keys: JwksCache, headers: Headers) -> bool:
    try:
        request: Any = SimpleNamespace(scope=_scope(headers))
        await verify_local_bearer_request(keys, request)
    except HTTPAuthenticationError:
        return False
    return True


async def _session_door(keys: JwksCache, headers: Headers) -> bool:
    try:
        await _verify_bearer_headers(keys, tuple(_raw(headers)), _scope(headers))
    except PermissionError:
        return False
    return True


async def _served(app: Any, headers: Headers, **request: Any) -> int:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://door") as http:
        answer = await http.request(headers=headers, **request)
        return answer.status_code


async def _ok(_scope: Any, _receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


async def _gateway_door(keys: JwksCache, headers: Headers) -> bool:
    from arbora.security.request_identity import ActorIdentityMiddleware
    from arbora.security.signed_ingress import SignedIngressSlot

    app = ActorIdentityMiddleware(_ok, keys, SignedIngressSlot())
    return await _served(app, headers, method="POST", url=PATH) == 200


async def _boundary_door(keys: JwksCache, headers: Headers) -> bool:
    from arbora.security.http_boundary import AuthenticationBoundaryMiddleware

    app = AuthenticationBoundaryMiddleware(_ok, keys)
    return await _served(app, headers, method="POST", url=PATH) == 200


async def _mcp_door(keys: JwksCache, headers: Headers) -> bool:
    from fastmcp import FastMCP

    from arbora.mcp_server.backing.server_auth import _hardened_jwt_verifier

    verifier = _hardened_jwt_verifier(
        keys.config,
        jwks_uri=JWKS_URI,
        issuer=ISSUER,
        audience=AUDIENCE,
        algorithm="RS256",
    )
    app = FastMCP("door", auth=verifier).http_app(path="/mcp")
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "caller", "version": "1"},
        },
    }
    accept = [("accept", "application/json, text/event-stream")]
    async with app.router.lifespan_context(app):
        status = await _served(
            app, headers + accept, method="POST", url=PATH, json=body
        )
    assert status in {200, 401}
    return status == 200


async def _a2a_door(keys: JwksCache, headers: Headers) -> bool:
    """The authenticator that the served A2A door gets from the host."""
    door = AmbientHTTPAuthenticator(
        session_for_request=partial(verified_bearer_session_for_request, keys)
    )
    request = Request({"type": "http", "query_string": b"", **_scope(headers)})
    try:
        await door.authenticate(request)
    except HTTPAuthenticationError:
        return False
    return True


DOORS: dict[str, Door] = {
    "a2a": _a2a_door,
    "operations": _operations_door,
    "session": _session_door,
    "gateway": _gateway_door,
    "boundary": _boundary_door,
    "mcp": _mcp_door,
}


@pytest.fixture(autouse=True)
def _named_addresses() -> None:
    """The deployment of these tests names each address it calls."""
    bind_address_rule(lambda _url: True)


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> JwksCache:
    for name, value in {
        "AUTH_JWT_ISSUER": ISSUER,
        "AUTH_JWT_AUDIENCE": AUDIENCE,
        "AUTH_JWT_JWKS_URI": JWKS_URI,
        "KG_POLICY_VERSION": "own-credential-test",
        "MCP_CLIENT_AUTH": "oidc-client-credentials",
        "OIDC_CLIENT_ID": CLIENT,
        "OIDC_CLIENT_SECRET_REF": "env://TEST_OWN_CLIENT_SECRET",
        "TEST_OWN_CLIENT_SECRET": "only-arbora-holds-this",
        "OIDC_AUDIENCE": AUDIENCE,
        "OIDC_TOKEN_URL": "https://issuer.example.test/token",
        "MCP_ALLOWED_HOSTS": DOOR,
    }.items():
        monkeypatch.setenv(name, value)

    async def fetch(_keys: JwksCache, _uri: str) -> Any:
        return JWKS

    monkeypatch.setattr("arbora.security.auth.fetch_jwks", fetch)
    return JwksCache(RuntimeConfig())


def _token(**changes: Any) -> str:
    now = int(time.time())
    lifetime = {"iat": now, "nbf": now - 5, "exp": now + 300}
    # The operations door serves only a token that says whether a person holds it.
    kind = {"jti": "token-1", "principal_kind": "human"}
    return mint(**{**kind, **lifetime, **changes})


def _own_token(**changes: Any) -> str:
    own = {"sub": SUBJECT, "client_id": None, "azp": CLIENT}
    return _token(**{**own, "principal_kind": "service", **changes})


def _bearer(token: str, *proofs: str) -> Headers:
    return [
        ("authorization", f"Bearer {token}"),
        *((PROOF_HEADER, proof) for proof in proofs),
    ]


@pytest.mark.parametrize("door", DOORS)
def test_a_connector_cannot_return_the_credential_it_received(
    keys: JwksCache, door: str
) -> None:
    enter = DOORS[door]
    assert asyncio.run(enter(keys, _bearer(_token()))), "another client is served"
    assert not asyncio.run(enter(keys, _bearer(_own_token())))


@pytest.mark.parametrize("door", DOORS)
def test_an_own_call_is_served_only_with_its_proof(keys: JwksCache, door: str) -> None:
    enter, token = DOORS[door], _own_token()
    process = own_process(keys.config)
    proof = process.proof(CLIENT, token, "POST", PATH)
    assert asyncio.run(enter(keys, _bearer(token, proof)))
    refused = {
        "another token's proof": [
            process.proof(CLIENT, _own_token(jti="other"), "POST", PATH)
        ],
        "another path": [process.proof(CLIENT, token, "POST", "/other")],
        "another method": [process.proof(CLIENT, token, "GET", PATH)],
        "two proofs": [proof, proof],
        "no mac": [proof.partition(".")[0]],
        "not a proof": ["yes"],
    }
    for case, proofs in refused.items():
        assert not asyncio.run(enter(keys, _bearer(token, *proofs))), case


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
@pytest.mark.parametrize("door", sorted(DOORS.keys() - {"mcp"}))
def test_a_token_that_lives_too_long_opens_no_door(keys: JwksCache, door: str) -> None:
    """MCP checks it at ``initialize`` and at each call, see ``test_mcp_bearer_ingress``."""
    enter, now = DOORS[door], int(time.time())
    assert asyncio.run(enter(keys, _bearer(_token(exp=now + 300))))
    for changes in ({"exp": now + 3600}, {"iat": None}):
        assert not asyncio.run(enter(keys, _bearer(_token(**changes)))), changes


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_the_holder_of_a_token_that_lives_too_long_learns_why(keys: JwksCache) -> None:
    from arbora.api.http.auth import (
        AmbientHTTPAuthenticator,
        verified_bearer_session_for_request,
    )
    from arbora.api.http.routes import error_response

    async def session(request: Any) -> Any:
        return await verified_bearer_session_for_request(keys, request)

    long = _token(exp=int(time.time()) + 3600)
    raw = {"type": "http", "query_string": b"", **_scope(_bearer(long))}
    door = AmbientHTTPAuthenticator(session_for_request=session)
    with pytest.raises(HTTPAuthenticationError) as caught:
        asyncio.run(door.authenticate(Request(raw)))
    assert caught.value.code == "TOKEN_TOO_LONG_LIVED"
    assert "5 are allowed" in str(caught.value) and long not in str(caught.value)
    answer = error_response(caught.value.code, digest="d", op="agents.tasks.list")
    assert answer.status_code == 401
    assert "ARBORA_PERSON_TOKEN_MINUTES" in bytes(answer.body).decode()


def test_a_proof_ends_and_needs_the_client_secret(
    keys: JwksCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = _own_token()
    claims = {"azp": CLIENT, "sub": SUBJECT}
    call = (token, "POST", PATH)
    process = own_process(keys.config)
    proof = process.proof(CLIENT, token, "POST", PATH)
    assert process.proves(claims, call, proof)
    now = time.time()
    with monkeypatch.context() as later:
        later.setattr("time.time", lambda: now + PROOF_LIFETIME_SECONDS + 1)
        assert not process.proves(claims, call, proof)
    far = f"{int(now) + 3600}." + process._mac(CLIENT, call, f"{int(now) + 3600}")
    assert not process.proves(claims, call, far), "a long proof is no proof"
    monkeypatch.setenv("TEST_OWN_CLIENT_SECRET", "a-connector-guesses")
    assert not process.proves(claims, call, proof)
    monkeypatch.delenv("TEST_OWN_CLIENT_SECRET")
    assert not process.proves(claims, call, proof), "an unreadable secret refuses"


def test_the_subject_of_a_minted_token_is_refused_whatever_client_it_names(
    keys: JwksCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.security.client_credentials import get_provider

    # The issuer gave the service account an address and names no client.
    token = _own_token(azp=None, email="service@example.test")
    assert asyncio.run(_operations_door(keys, _bearer(token)))
    provider = get_provider(keys.config)
    assert provider is not None
    answer = json.dumps({"access_token": token, "expires_in": 300}).encode()
    monkeypatch.setattr(provider, "_fetch_oidc_token_body", lambda: answer)
    provider.get_token()
    assert not asyncio.run(_operations_door(keys, _bearer(token)))


def test_the_process_credential_mints_the_process_and_opens_no_door(
    keys: JwksCache,
) -> None:
    from arbora.security.request_identity import mint_actor_from_token_sync

    token = _token(
        sub="process-subject",
        client_id="another-process-client",
        principal_kind="service",
    )
    assert mint_actor_from_token_sync(token, keys).actor_id == "process-subject"
    assert not asyncio.run(_operations_door(keys, _bearer(token)))


@pytest.mark.spec("ARBORA-OPS-R931.3")
def test_only_a_credential_of_this_process_is_arbora_itself(keys: JwksCache) -> None:
    from arbora.security.request_identity import (
        actor_from_claims,
        mint_actor_from_token_sync,
    )

    def own(**changes: Any) -> bool:
        claims = {"sub": "robot", "tenant_id": "t", "client_id": "robot-client"}
        return actor_from_claims({**claims, **changes}, keys.config).own_process

    assert mint_actor_from_token_sync(_own_token(), keys).own_process
    assert own(azp=CLIENT, client_id=CLIENT)
    # Another service account, and a person who came through the client of arbora.
    assert not own() and not own(principal_kind="service")
    assert not own(azp=CLIENT, client_id=CLIENT, email="ada@example.test")


def test_a_person_who_signs_in_through_the_same_client_is_served(
    keys: JwksCache,
) -> None:
    person = _own_token(sub="usr:ada", email="ada@example.test", principal_kind="human")
    assert asyncio.run(_operations_door(keys, _bearer(person)))
    service = _own_token(
        email="service@example.test",
        preferred_username=f"service-account-{CLIENT}",
        principal_kind=None,
    )
    assert not asyncio.run(_operations_door(keys, _bearer(service)))


@pytest.mark.parametrize(
    "url",
    [
        f"https://{DOOR}/mcp",
        f"https://{DOOR}:9001/mcp",
        f"http://{DOOR}/mcp",
        "https://connector.example.test/mcp",
    ],
)
def test_no_call_over_the_network_carries_the_proof(
    keys: JwksCache, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    from arbora.security.client_credentials import child_auth, get_provider

    token = _own_token()
    provider = get_provider(keys.config)
    monkeypatch.setattr(provider, "get_token", lambda **_kw: token)
    auth = child_auth(None, keys.config)
    assert auth is not None

    async def sent() -> httpx.Request:
        flow = auth.async_auth_flow(httpx.Request("POST", url))
        request = await anext(flow)
        await flow.aclose()
        return request

    for request in (
        asyncio.run(sent()),
        next(auth.sync_auth_flow(httpx.Request("POST", url))),
    ):
        assert request.headers["authorization"] == f"Bearer {token}"
        assert PROOF_HEADER not in request.headers


def test_the_url_of_the_own_door_gets_no_service_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.fleet.server_class import policy_for_url
    from arbora.fleet.server_registry import ServerRegistryView, install_registry_view

    monkeypatch.setenv("MCP_ALLOWED_HOSTS", DOOR)
    view = ServerRegistryView()
    view.replace(())
    install_registry_view(view)
    try:
        assert not policy_for_url(f"https://{DOOR}/mcp").sends_arbora_credentials
    finally:
        install_registry_view(None)


@pytest.fixture
def bearer_file(
    keys: JwksCache, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Path:
    """The mode in which another process renews arbora's token in a file."""
    path = tmp_path / "bearer"
    monkeypatch.setenv("MCP_CLIENT_AUTH", "rotating-file-bearer")
    monkeypatch.setenv("MCP_BEARER_TOKEN_FILE", str(path))
    for name in ("OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET_REF"):
        monkeypatch.delenv(name)
    _write(path, _own_token(sub="file-subject", azp="the-refresh-client"))
    return path


def _write(path: Path, token: str) -> None:
    path.touch(mode=0o600)
    path.write_text(token, encoding="utf-8")


@pytest.mark.parametrize("door", DOORS)
def test_a_token_from_the_bearer_file_opens_no_door(
    keys: JwksCache, bearer_file: Path, door: str
) -> None:
    # Nothing was sent yet: this is the first request after a restart.
    token = bearer_file.read_text(encoding="utf-8")
    assert not asyncio.run(DOORS[door](keys, _bearer(token)))
    assert asyncio.run(DOORS[door](keys, _bearer(_token())))


def test_a_token_sent_before_the_file_changed_opens_no_door(
    keys: JwksCache, bearer_file: Path
) -> None:
    from arbora.security.client_credentials import child_auth

    sent = bearer_file.read_text(encoding="utf-8")
    auth = child_auth(None, keys.config)
    assert auth is not None
    next(auth.sync_auth_flow(httpx.Request("POST", "https://connector.example.test/")))
    _write(bearer_file, _own_token(sub="next-subject", azp="the-refresh-client"))
    assert not asyncio.run(_operations_door(keys, _bearer(sent)))


def test_a_person_whose_token_is_in_the_bearer_file_is_served(
    keys: JwksCache, bearer_file: Path
) -> None:
    from arbora.security.client_credentials import child_auth

    person = _token(sub="usr:ada", email="ada@example.test")
    _write(bearer_file, person)
    auth = child_auth(None, keys.config)
    assert auth is not None
    next(auth.sync_auth_flow(httpx.Request("POST", "https://connector.example.test/")))
    assert asyncio.run(_operations_door(keys, _bearer(person)))


def test_a_process_credential_with_an_address_opens_no_door(keys: JwksCache) -> None:
    from arbora.security.request_identity import mint_actor_from_token_sync

    token = _token(
        sub="process-with-address",
        client_id="another-process-client",
        email="service@example.test",
        principal_kind="service",
    )
    mint_actor_from_token_sync(token, keys)
    assert not asyncio.run(_operations_door(keys, _bearer(token)))


def test_the_proof_covers_the_query(keys: JwksCache) -> None:
    token = _own_token()
    proof = own_process(keys.config).proof(CLIENT, token, "POST", f"{PATH}?dry_run=1")
    for query, served in ((b"dry_run=1", True), (b"dry_run=0", False), (b"", False)):
        request: Any = SimpleNamespace(
            scope={**_scope(_bearer(token, proof)), "query_string": query}
        )
        call = verify_local_bearer_request(keys, request)
        if served:
            asyncio.run(call)
            continue
        with pytest.raises(HTTPAuthenticationError):
            asyncio.run(call)


def test_the_proof_header_is_redacted_like_the_authorization() -> None:
    from arbora.deployment.config_generator import _SENSITIVE_MAPPING_KEYS
    from arbora.fleet.feeds import _SENSITIVE_KEYS

    assert PROOF_HEADER in _SENSITIVE_MAPPING_KEYS
    assert PROOF_HEADER in _SENSITIVE_KEYS


#: Every place that verifies a signed token, and why it is allowed to.
VERIFIERS = {
    ("security/auth.py", "_decode_jwt"): "the decoder",
    ("security/auth.py", "decode_door_token"): "every door but the MCP one",
    ("security/request_identity.py", "_decode_own_token"): "the own credential",
    ("security/system_session.py", "_mint_local_process_authority"): "in memory",
    ("security/bearer.py", "_decode"): "a check ahead of decode_door_token",
    ("security/connector_identity.py", "_verified_claims"): (
        "a deployed connector; its caller refuses the own credential"
    ),
    ("identity/oidc_transport.py", None): "the identity token of a sign-in",
    ("mcp_server/backing/server_auth.py", "_Verifier"): "the MCP door",
}


def _verifying(tree: ast.AST) -> set[str]:
    found: set[str] = set()

    def visit(node: ast.AST, owner: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            owner = node.name
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith(
            ("_decode_jwt", "jwt.decode", "JWTVerifier")
        ):
            found.add(owner)
        if isinstance(node, ast.ClassDef) and any(
            ast.unparse(base).endswith("JWTVerifier") for base in node.bases
        ):
            found.add(node.name)
        for child in ast.iter_child_nodes(node):
            visit(child, owner)

    visit(tree, "")
    return found


def test_no_new_door_verifies_a_token_by_itself() -> None:
    root = Path(arbora.__file__).parent
    allowed = {(path, owner) for path, owner in VERIFIERS if owner is not None}
    whole_files = {path for path, owner in VERIFIERS if owner is None}
    found = set()
    for source in sorted(root.rglob("*.py")):
        path = source.relative_to(root).as_posix()
        if path in whole_files or path.startswith("tests/"):
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        found |= {(path, owner) for owner in _verifying(tree)}
    assert found == allowed, (
        "a new verifier must decode through decode_door_token, which refuses "
        "arbora's own credential"
    )
