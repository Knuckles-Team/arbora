"""The browser way that a person takes, from an empty store (ARBORA-IDENTITY-R009.3).

The web interface signs people in at the provider and sends the provider's access token to
arbora. Only the provider holds its private key; arbora sees the public one.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import time
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
import msgpack
import pytest
from fastmcp.exceptions import ToolError

from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.fleet.child_resilience import MCPError
from tests._boot_model import REPLY
from tests.identity._browser import Browser
from tests.identity.test_host_commands_real_boot import run_command
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    TENANT,
    _booted_stack,
    _free_port,
    _Issuer,
    _mcp_session,
    _structured,
    _wait,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]
CLIENT = "web"


class PeopleIssuer(_Issuer):
    """The fixture's issuer as a provider for browsers, named by its own address."""

    people: Callable[[dict[str, str]], tuple[int, bytes]]

    def __init__(self) -> None:
        super().__init__()
        self.name = self.origin

    def page(self, path: str) -> tuple[int, bytes]:
        if not path.endswith("/.well-known/openid-configuration"):
            return super().page(path)
        document = {
            "issuer": self.name,
            "authorization_endpoint": f"{self.origin}/authorize",
            "token_endpoint": self.token_url,
            "jwks_uri": self.jwks_uri,
            "end_session_endpoint": f"{self.origin}/logout",
        }
        return 200, json.dumps(document).encode()

    def exchange(self, form: bytes, proof: str) -> tuple[int, bytes]:
        asked = dict(parse_qsl(form.decode()))
        if asked.get("grant_type") in ("authorization_code", "refresh_token"):
            return self.people(asked)
        return super().exchange(form, proof)


class Provider:
    """The people of the fixture's issuer: who signs in, and what their token states."""

    def __init__(self, issuer: Any) -> None:
        self._issuer = issuer
        issuer.people = self.answer
        self._codes: dict[str, tuple[str, dict[str, Any]]] = {}
        self._refresh: dict[str, tuple[str, dict[str, Any]]] = {}
        self._again: dict[str, dict[str, list[str]]] = {}
        #: What an ID token states beside the sign-in now, for a sign-in once more.
        self.signs_in_again: dict[str, Any] = {}

    def approve(self, location: str, who: str, facts: dict[str, Any]) -> dict[str, str]:
        asked = parse_qs(urlsplit(location).query)
        code = secrets.token_hex(8)
        self._codes[code] = (who, facts)
        self._again[code] = asked
        return {"state": asked["state"][0], "code": code}

    def answer(self, asked: dict[str, str]) -> tuple[int, bytes]:
        held = self._codes.pop(asked.get("code", ""), None) or self._refresh.pop(
            asked.get("refresh_token", ""), None
        )
        if held is None:
            return 400, b'{"error": "invalid_grant"}'
        now, refresh = int(time.time()), secrets.token_hex(8)
        self._refresh[refresh] = held
        body = {
            "access_token": self._token(*held),
            "refresh_token": refresh,
            "expires_in": held[1].get("exp", now + 300) - now,
        }
        body |= self._id_token(held[0], self._again.pop(asked.get("code", ""), {}))
        return 200, json.dumps(body).encode()

    def _id_token(self, who: str, asked: dict[str, list[str]]) -> dict[str, str]:
        """The ID token of a sign-in once more, which names the nonce of its start."""
        if asked.get("max_age") != ["0"]:
            return {}
        stated = {"aud": CLIENT, "auth_time": int(time.time())}
        stated |= {"nonce": asked["nonce"][0], **self.signs_in_again}
        kept = {k: v for k, v in stated.items() if v is not None}
        return {"id_token": self._token(who, kept)}

    def _token(self, who: str, facts: dict[str, Any]) -> str:
        from joserfc import jwt

        from tests.test_real_boot import AUDIENCE

        now = int(time.time())
        claims = {
            "iss": self._issuer.name,
            "aud": AUDIENCE,
            "sub": who,
            "azp": CLIENT,
            "email": f"{who}@boot.example",
            "preferred_username": who,
            "tenant_id": TENANT,
            "iat": now,
            "exp": now + 300,
            **facts,
        }
        header = {"alg": "RS256", "typ": "at+jwt", "kid": "boot-test"}
        return jwt.encode(header, claims, self._issuer._key)


@contextlib.contextmanager
def installation(
    prepare: Callable[[dict[str, Any]], None] = lambda _value: None,
    issuer_type: type[_Issuer] = PeopleIssuer,
    **settings: str,
) -> Iterator[tuple[dict[str, Any], dict[str, str], Provider, Any]]:
    port = _free_port()
    origin = f"https://localhost:{port}"
    seen: dict[str, Any] = {}

    def before_serve(value: dict[str, Any]) -> None:
        issuer = value["issuer"]
        seen.update(value, provider=Provider(issuer))
        prepare(value)
        value["env"].update(
            ENABLE_WEB_UI="true",
            WEBUI_ORIGIN=origin,
            WEBUI_OIDC_CLIENT_ID=CLIENT,
            ARBORA_WEBUI_PORT=str(port),
            **{
                "WEBUI_OIDC_CLIENT_SECRET": secrets.token_hex(8),
                "ARBORA_ADMIN_CLAIM": "groups=it",
                **settings,
            },
        )
        path = value["config_dir"] / "config.json"
        held = json.loads(path.read_text())
        held.pop("ENABLE_WEB_UI", None)
        path.write_text(json.dumps(held))

    with _booted_stack(
        process_token_roles=PROCESS_IDENTITY_ROLES,
        process_token_email=False,
        claim_tenant=False,
        issuer_type=issuer_type,
        before_serve=before_serve,
    ) as stack:

        def reachable() -> bool:
            with contextlib.suppress(httpx.HTTPError, ValueError):
                return Browser(port, origin).session().get("authenticated") is False
            return False

        _wait(reachable, timeout=180, what="the web interface", logs=stack["logs"])
        try:
            yield stack, seen["env"], seen["provider"], lambda: Browser(port, origin)
        except AssertionError:
            print(stack["logs"]()[-20_000:])
            raise


def arrive(provider: Provider, browser: Any, who: str, **facts: Any) -> Any:
    """The way of a click: to the provider, and back with a code."""
    person = browser()
    started = person.send("GET", "/auth/login?next=/")
    assert started.status_code == 302, started.text
    query = httpx.QueryParams(provider.approve(started.headers["location"], who, facts))
    answer = person.send("GET", f"/auth/callback?{query}")
    assert answer.status_code == 302, answer.text
    return person


def enter(provider: Provider, browser: Any, who: str, **facts: Any) -> Any:
    """A click that ends in the page, signed in."""
    person = arrive(provider, browser, who, **facts)
    session = person.session()
    assert session["authenticated"] is True, session
    return person


def call(person: Any, operation: str, body: dict[str, Any]) -> tuple[int, Any]:
    """One request of the page, which gives each of them a key of its own."""
    key = {"Idempotency-Key": secrets.token_hex(8)}
    answer = person.send("POST", f"/api/v1/ops/{operation}", json=body, headers=key)
    with contextlib.suppress(ValueError):
        return answer.status_code, answer.json()
    return answer.status_code, answer.text


def confirm(person: Any, operation: str, body: dict[str, Any]) -> tuple[int, Any]:
    """:func:`call`, and once more with the preview when arbora asks for that."""
    status, answer = call(person, operation, body)
    if status != 428:
        return status, answer
    headers = {
        "Idempotency-Key": secrets.token_hex(8),
        "Arbora-Plan-Ref": answer["error"]["details"]["plan_ref"],
    }
    path = f"/api/v1/ops/{operation}"
    done = person.send("POST", path, json=body, headers=headers)
    return done.status_code, done.json()


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_a_person_of_the_provider_works_after_the_first_click() -> None:
    settings: dict[str, Any] = {
        "ARBORA_REQUIRED_CLAIM": "groups=staff",
        "ARBORA_EDITOR_CLAIM": "groups=writers",
        "ARBORA_ADMIN_CLAIM": "groups=it",
    }
    with installation(**settings) as (stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        ada = enter(provider, browser, "ada", groups=["staff"])
        found = {
            "session": ada.session(),
            "read": call(ada, "query.uql", {"text": "MATCH () |> LIMIT 2"}),
            "tasks": call(ada, "agents.tasks.list", {}),
            "own": call(ada, "identity.self.get", {}),
            "own_sessions": call(ada, "identity.self.sessions.list", {}),
            "save": call(ada, "preferences.set", {"value": {"theme": "dark"}}),
        }
        chat = {
            "id": "first",
            "trigger": "submit-message",
            "messages": [
                {
                    "id": "m1",
                    "role": "user",
                    "parts": [{"type": "text", "text": "Say hello."}],
                }
            ],
        }
        answer = ada.send("POST", "/api/chats/messages", json=chat)
        found["chat"] = (answer.status_code, answer.text[-1500:])
        found["guest"] = arrive(
            provider, browser, "guest", groups=["visitors"]
        ).session()
        seen = json.dumps(found, indent=1, default=str)
        names = ("read", "tasks", "own", "own_sessions", "save", "chat")
        refused = [name for name in names if found[name][0] != 200]
        if refused or found["guest"]["authenticated"]:
            pytest.fail(f"{refused}\n{seen}\n{stack['logs']()[-9000:]}")


@pytest.mark.spec("ARBORA-IDENTITY-R013.8")
def test_arbora_starts_without_the_provider_and_signs_in_when_it_is_back() -> None:
    down = {"now": True}

    def prepare(value: dict[str, Any]) -> None:
        issuer = value["issuer"]
        grant = issuer.grant
        issuer.grant = lambda proof: (503, b"{}") if down["now"] else grant(proof)

    settings: dict[str, Any] = {"ARBORA_ADMIN_CLAIM": "groups=it"}
    with installation(prepare, **settings) as (stack, env, provider, browser):
        assert "arbora starts, but" in stack["logs"]()
        down["now"] = False
        code, out = run_command(env, "setup")
        assert (code, out["detail"]["provider"]) == (0, "registered"), out
        code, out = run_command(env, "register-broker")
        assert (code, out["detail"]["created"]) == (0, False), out

        def signed_in() -> bool:
            with contextlib.suppress(AssertionError):
                return bool(enter(provider, browser, "ada", groups=["staff"]))
            return False

        _wait(signed_in, timeout=120, what="the first sign-in", logs=stack["logs"])
        # A restart keeps the keys that arbora made, and with them the open session.
        ada = enter(provider, browser, "ada", groups=["staff"])
        stack["restart_arbora"]()

        def still_in() -> bool:
            with contextlib.suppress(httpx.HTTPError, ValueError):
                return ada.session().get("authenticated") is True
            return False

        _wait(still_in, timeout=120, what="the kept session", logs=stack["logs"])


@pytest.mark.spec("ARBORA-IDENTITY-R054")
def test_a_person_who_is_locked_out_on_the_host_is_out_at_once() -> None:
    settings: dict[str, Any] = {"ARBORA_REQUIRED_CLAIM": "groups=staff"}
    with installation(**settings) as (_stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        ada = enter(provider, browser, "ada", groups=["staff"])
        bob = enter(provider, browser, "bob", groups=["staff"])
        assert call(ada, "agents.tasks.list", {})[0] == 200
        code, out = run_command(env, "disable", "--person", "ada")
        assert code == 0, out
        locked = time.time()
        assert call(ada, "agents.tasks.list", {})[0] in (401, 403)
        assert call(bob, "agents.tasks.list", {})[0] == 200
        with pytest.raises(AssertionError):
            enter(provider, browser, "ada", groups=["staff"])
        code, out = run_command(env, "enable", "--person", "ada")
        assert code == 0, out
        # A lock-out counts for every sign-in of the 30 seconds after it, too.
        time.sleep(max(0.0, locked + 32 - time.time()))
        again = enter(provider, browser, "ada", groups=["staff"])
        assert call(again, "agents.tasks.list", {})[0] == 200


def _api(
    stack: dict[str, Any],
    token: str,
    operation: str = "agents.tasks.list",
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    return httpx.post(
        f"{stack['base_url']}/api/v1/ops/{operation}",
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": secrets.token_hex(8),
        },
        json=body or {},
        timeout=120,
    )


def _ask(person: Any, text: str) -> tuple[int, str]:
    """One message in the page's chat, and what comes back."""
    part = {"type": "text", "text": text}
    message = {"id": secrets.token_hex(4), "role": "user", "parts": [part]}
    chat = {
        "id": secrets.token_hex(8),
        "trigger": "submit-message",
        "messages": [message],
    }
    answer = person.send("POST", "/api/chats/messages", json=chat)
    return answer.status_code, answer.text


def _catalog_statuses(person: Any) -> list[int]:
    """The three catalog routes of the page, read as the person (ARBORA-HOST-R018)."""
    routes = ("tools", "skills", "workflows/capabilities")
    return [person.send("GET", f"/api/enhanced/{path}").status_code for path in routes]


@pytest.mark.spec("ARBORA-OPS-R867.11")
@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
def test_ordinary_people_chat_and_save_at_once_and_only_in_our_own_page() -> None:
    """The store is new, so every other write still waits for a confirmation."""
    with installation() as (stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        ada = enter(provider, browser, "ada")
        bob = enter(provider, browser, "bob")
        found: dict[str, Any] = {
            "ada_chats": _ask(ada, "Hello from ada."),
            "bob_chats": _ask(bob, "Hello from bob."),
            "saves": call(ada, "preferences.set", {"value": {"theme": "dark"}}),
            "reads": call(ada, "preferences.get", {}),
            "bob_reads": call(bob, "preferences.get", {}),
            "ada_tasks": call(ada, "agents.tasks.list", {}),
            "bob_tasks": call(bob, "agents.tasks.list", {}),
            "catalog": _catalog_statuses(ada),
        }
        tool = provider._token("ada", {"azp": "tool"})
        body = {"value": {"theme": "light"}}
        elsewhere = _api(stack, tool, "preferences.set", body)
        found["elsewhere"] = (elsewhere.status_code, elsewhere.text)
        shown = json.dumps(found, indent=1, default=str)[-9000:]
        print(shown)
        for name in ("ada_chats", "bob_chats"):
            assert found[name][0] == 200 and REPLY in found[name][1], shown
        assert found["saves"][0] == 200, shown
        assert "dark" in json.dumps(found["reads"][1]), shown
        assert "dark" not in json.dumps(found["bob_reads"][1]), shown
        # The page itself keeps the workflows for an administrator.
        assert found["catalog"] == [200, 200, 403], shown
        assert elsewhere.status_code == 428, shown
        assert "CONFIRMATION_REQUIRED" in elsewhere.text, shown
        mine = {
            row["task_id"] for row in found["ada_tasks"][1]["result"]["value"]["items"]
        }
        his = {
            row["task_id"] for row in found["bob_tasks"][1]["result"]["value"]["items"]
        }
        assert mine and his and not mine & his, shown
        for task in mine:
            for operation in ("agents.tasks.get", "agents.tasks.cancel"):
                status, answer = call(bob, operation, {"task_id": task})
                assert status != 200, (operation, answer)


def _mcp(stack: dict[str, Any], token: str) -> str:
    """What the MCP door answers: ``ok``, or its refusal."""

    async def ask() -> str:
        async with await _mcp_session({**stack, "token": token}) as client:
            asked = {"op": "agents.tasks.list", "params": {}}
            answer = _structured(await client.call_tool("ask", asked))
        return "ok" if answer["ok"] else json.dumps(answer)

    try:
        return asyncio.run(ask())
    except (ToolError, MCPError, RuntimeError, httpx.HTTPError) as refused:
        return f"{type(refused).__name__}: {refused}"


def _is_out(stack: dict[str, Any], token: str, status: int, reason: str) -> None:
    answer = _api(stack, token)
    assert answer.status_code == status, answer.text
    assert reason in answer.text
    assert _mcp(stack, token) != "ok"


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_a_long_token_stops_working_when_its_person_is_disabled() -> None:
    """At every door, for the lives that the usual providers give, without a setting."""
    with installation() as (stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        issued = int(time.time())
        tokens = {
            minutes: provider._token(
                "ada", {"iat": issued, "exp": issued + minutes * 60, "azp": client}
            )
            for minutes, client in (
                (5, "tool"),
                (60, "tool"),
                (90, CLIENT),
                (180, CLIENT),
            )
        }
        # Old enough that the 30 seconds of clock difference do not save it later.
        tokens[59] = provider._token(
            "ada", {"iat": issued - 60, "exp": issued + 59 * 60, "azp": "tool"}
        )
        too_long = tokens.pop(180)
        refused = _api(stack, too_long)
        assert refused.status_code == 401
        assert "ARBORA_PERSON_TOKEN_MINUTES" in refused.text
        assert _mcp(stack, too_long) != "ok"
        page = enter(provider, browser, "ada", exp=issued + 3600)
        for token in tokens.values():
            assert _api(stack, token).status_code == 200, stack["logs"]()
            assert _mcp(stack, token) == "ok"
        assert call(page, "agents.tasks.list", {})[0] == 200
        code, out = run_command(env, "disable", "--person", "ada")
        assert code == 0, out
        now = int(time.time())
        renewed = {"iat": now, "exp": now + 300, "azp": "tool"}
        for token in tokens.values():
            _is_out(stack, token, 401, "TOKEN_SUPERSEDED")
        _is_out(stack, provider._token("ada", renewed), 403, "PERSON_REFUSED")
        assert call(page, "agents.tasks.list", {})[0] in (401, 403)
        code, out = run_command(env, "enable", "--person", "ada")
        assert code == 0, out
        assert _api(stack, tokens[59]).status_code == 401
        assert _mcp(stack, tokens[59]) != "ok"
        assert call(page, "agents.tasks.list", {})[0] in (401, 403)


@pytest.mark.spec("ARBORA-IDENTITY-R009.8")
def test_a_right_withdrawn_while_an_approval_waits_counts_at_its_use() -> None:
    operation = "eg.graph.CreateNodeIfAbsent"

    def body(name: str) -> dict[str, Any]:
        packed = list(msgpack.packb({"name": name}, use_bin_type=True))
        return {"node_id": f"note:{name}", "properties_msgpack": packed}

    settings: dict[str, Any] = {"ARBORA_EDITOR_CLAIM": "groups=writers"}
    with installation(**settings) as (_stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        ada = enter(provider, browser, "ada", groups=["writers"])
        kept = confirm(ada, operation, body("kept"))
        assert kept[0] == 200, kept
        status, waits = call(ada, operation, body("late"))
        assert status == 428, waits
        # The provider takes her out of the group; her next sign-in elsewhere says so.
        again = enter(provider, browser, "ada", groups=["staff"])
        plan = {"Arbora-Plan-Ref": waits["error"]["details"]["plan_ref"]}
        found = {}
        for name, person in (("earlier", ada), ("again", again)):
            answer = person.send(
                "POST",
                f"/api/v1/ops/{operation}",
                json=body("late"),
                headers={"Idempotency-Key": secrets.token_hex(8), **plan},
            )
            found[name] = (answer.status_code, answer.text[:400])
        assert {status for status, _ in found.values()} <= {401, 403}, found
        assert call(again, "agents.tasks.list", {})[0] == 200
