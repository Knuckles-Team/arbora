"""Sign-in with a local account on a fresh installation (ARBORA-IDENTITY-R013.8).

An empty store, ``arbora-identity claim`` on a terminal, a person's account, then the
browser's own requests to the served web interface, also after a restart of arbora. The engine, arbora and the web interface are the real ones; only
the secret store that holds the issuer's signing key is a stand-in.
"""

from __future__ import annotations

import asyncio
import contextlib
import http.server
import json
import secrets
import threading
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from tests.identity.test_host_commands_real_boot import PASSWORD, run_command
from tests.test_real_boot import (
    AUDIENCE,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    _free_port,
    _wait,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]


@contextlib.contextmanager
def _key_store(ring: dict[str, Any]) -> Iterator[str]:
    """The two reads arbora sends its secret store: the token's lookup and the key ring."""
    data = {"data": {"value": json.dumps(ring)}, "metadata": {"version": 1}}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            known = {
                "/v1/auth/token/lookup-self": {"data": {"policies": ["reader"]}},
                "/v1/secret/data/arbora/identity/issuer-signing-keys": {"data": data},
            }
            answer = known.get(self.path.split("?")[0])
            body = json.dumps(answer or {"errors": []}).encode()
            self.send_response(200 if answer else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class Browser:
    """One browser behind the TLS endpoint the runbook asks for."""

    def __init__(self, port: int, origin: str) -> None:
        self._client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            headers={
                "Host": origin.removeprefix("https://"),
                "Origin": origin,
                "X-Forwarded-Proto": "https",
                "X-Forwarded-For": "127.0.0.1",
            },
            timeout=30,
        )
        self.cookies: dict[str, str] = {}

    def send(self, method: str, path: str, **more: Any) -> httpx.Response:
        held = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        headers = {"Cookie": held, **more.pop("headers", {})}
        answer = self._client.request(method, path, headers=headers, **more)
        for value in answer.headers.get_list("set-cookie"):
            name, _, held = value.split(";")[0].partition("=")
            self.cookies[name] = held
        return answer

    def sign_in(self, username: str, password: str) -> httpx.Response:
        body = {"username": username, "password": password}
        return self.send("POST", "/auth/login", json=body)

    def session(self) -> dict[str, Any]:
        return dict(self.send("GET", "/auth/session").json())

    def ask(self, operation: str) -> int:
        """The status of one read a page makes with the session."""
        proof = {"X-CSRF-Token": str(self.session().get("csrf_token"))}
        path = f"/api/v1/ops/{operation}"
        return self.send("POST", path, json={}, headers=proof).status_code

    def sign_out(self) -> httpx.Response:
        proof = {"X-CSRF-Token": str(self.session()["csrf_token"])}
        return self.send("POST", "/auth/logout", headers=proof)


@contextlib.contextmanager
def installation(
    *,
    claimed: bool = False,
    prepare: Callable[[dict[str, Any], str], None] = lambda _value, _origin: None,
) -> Iterator[tuple[dict[str, Any], dict, Any]]:
    """The web interface with arbora's own sign-in, over an unclaimed or a claimed store.

    The claimed store is the fixture's: external, with one provider, and claimed before
    the broker's entry was part of ``claim``.
    """
    port = _free_port()
    origin = f"https://localhost:{port}"
    seen: dict[str, Any] = {}
    with contextlib.ExitStack() as opened:

        def before_serve(value: dict[str, Any]) -> None:
            key = value["issuer"]._key.as_dict(private=True)
            ring = {"active": {**key, "alg": "RS256", "use": "sig"}}
            path = value["config_dir"] / "config.json"
            settings = {
                **json.loads(path.read_text()),
                "ENABLE_WEB_UI": "true",
                "WEBUI_AUTH_MODE": "eg",
                "WEBUI_ORIGIN": origin,
                "SECRETS_BACKEND": "vault",
                "SECRETS_VAULT_URL": opened.enter_context(_key_store(ring)),
                "VAULT_AUTH_METHOD": "token",
            }
            path.write_text(json.dumps(settings))
            value["env"].update(VAULT_TOKEN="reader", ARBORA_WEBUI_PORT=str(port))
            prepare(value, origin)
            seen.update(value)

        with _booted_stack(
            process_token_roles=PROCESS_IDENTITY_ROLES,
            process_token_email=False,
            claim_tenant=claimed,
            before_serve=before_serve,
        ) as stack:

            def reachable() -> bool:
                with contextlib.suppress(httpx.HTTPError):
                    return Browser(port, origin).session().get("authenticated") is False
                return False

            _wait(reachable, timeout=120, what="the web interface", logs=stack["logs"])
            yield stack, seen["env"], lambda: Browser(port, origin)


async def administer(
    value: dict[str, Any], family: str, op: str, request: Any, expect: str
) -> Any:
    """One engine identity request with the fixture's administrator authority."""
    from medulla import MedullaClient

    from arbora.identity.engine_admin import EngineIdentityAdmin

    claims = {
        "principal": PROCESS_SUBJECT,
        "tenant": TENANT,
        "audience": AUDIENCE,
        "agent_id": PROCESS_SUBJECT,
        "roles": ["identity:admin"],
        "scopes": ["identity:admin"],
        "policy_version": POLICY_VERSION,
        "delegation": [],
    }
    client = await MedullaClient.connect(
        socket_path=value["socket_path"],
        auth_secret=value["secret"],
        graph_name=TENANT_GRAPH,
        verified_context=claims,
    )
    try:
        return await EngineIdentityAdmin(graph=TENANT_GRAPH).identity(
            client, claims, family, op, request, expect=expect
        )
    finally:
        await client.close()


@pytest.mark.spec("ARBORA-IDENTITY-R013.8")
def test_a_person_signs_in_on_a_freshly_claimed_store() -> None:
    seen: dict[str, Any] = {}
    with installation(prepare=lambda value, _origin: seen.update(value)) as (
        stack,
        env,
        browser,
    ):
        code, out = run_command(env, "claim", "--username", "root", typed=PASSWORD)
        assert (code, out["detail"]["broker"]) == (0, "registered"), out
        code, out = run_command(env, "claim", "--username", "other", typed=PASSWORD)
        assert (code, out["detail"]["code"]) == (2, "CLAIM_ALREADY_DONE"), out

        password = secrets.token_urlsafe(24)
        person = {
            "username": "alice",
            "kind": "human",
            "password": password,
            "must_change": False,
            "roles": [],
            "groups": [],
        }
        asyncio.run(administer(seen, "user", "create", person, "principal"))
        assert browser().sign_in("alice", "another-password").status_code == 401
        alice = browser()
        answer = alice.sign_in("alice", password)
        assert answer.status_code == 200, (answer.text, stack["logs"]()[-6000:])
        assert alice.session()["authenticated"] is True

        stack["restart_arbora"]()
        again = browser()
        assert again.sign_in("alice", password).status_code == 200
        assert again.session()["authenticated"] is True


@pytest.mark.spec("ARBORA-IDENTITY-R013.8")
def test_arbora_starts_without_the_provider_and_signs_in_when_it_is_back() -> None:
    seen: dict[str, Any] = {}
    down = {"now": True}

    def prepare(value: dict[str, Any], _origin: str) -> None:
        issuer = value["issuer"]
        grant = issuer.grant
        issuer.grant = lambda proof: (503, b"{}") if down["now"] else grant(proof)
        seen.update(value)

    with installation(prepare=prepare) as (stack, env, browser):
        refused = browser().sign_in("alice", "a-password")
        assert refused.status_code == 503, refused.text
        assert "arbora starts, but" in stack["logs"]()

        down["now"] = False
        code, out = run_command(env, "claim", "--username", "root", typed=PASSWORD)
        assert (code, out["detail"]["broker"]) == (0, "registered"), out
        password = secrets.token_urlsafe(24)
        person = {"username": "alice", "kind": "human", "password": password}
        more = {"must_change": False, "roles": [], "groups": []}
        asyncio.run(administer(seen, "user", "create", person | more, "principal"))
        alice = browser()

        def signed_in() -> bool:
            return bool(alice.sign_in("alice", password).status_code == 200)

        _wait(signed_in, timeout=60, what="the sign-in", logs=stack["logs"])
        assert alice.session()["authenticated"] is True
