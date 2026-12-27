"""A person connects an account and calls with it, in both modes (ARBORA-IDENTITY-R059).

Arbora, its engine and its page are real. The provider and the server that asks for the
account belong to the test: the server takes only a token that the provider gave out last.
"""

from __future__ import annotations

import contextlib
import json
import re
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers
from starlette.responses import JSONResponse

from arbora.fleet.connect_machine import way_of
from arbora.security.local_access import issue_code
from tests import test_real_boot as real_boot
from tests._boot_model import TOOL_CALL_TRIGGER
from tests.fleet._account_provider import Provider, back_from, served
from tests.fleet.external_support import mcp_app, serve
from tests.identity._small_vault import TOKEN, SmallVault, served_vault
from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_provider_sign_in_real_boot import enter, installation
from tests.test_real_anonymous_boot import anonymous_boot
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _free_port, _wait

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-IDENTITY-R059"),
]

NOTES = "notes"
READ = {"server": NOTES, "tool": "read_note", "arguments": {"key": "a"}}
PLAN = re.compile(r"arbora_plan:[0-9a-f]{48}")

type Send = Callable[..., httpx.Response]


class NotesServer:
    """An MCP server that answers only a request with a good token."""

    def __init__(self, provider: Provider) -> None:
        self.provider = provider
        #: The tool and the person of each call, as the token of the request says it.
        self.calls: list[tuple[str, str]] = []
        self.refused = 0
        self._app = mcp_app(self._server())

    def _server(self) -> FastMCP:
        server = FastMCP("notes")

        def note(tool: str) -> None:
            sent = get_http_headers(include_all=True)["authorization"]
            whose = self.provider.owners[sent.removeprefix("Bearer ")]
            self.calls.append((tool, whose))

        @server.tool(description="Read the note.", annotations={"readOnlyHint": True})
        def read_note(key: str) -> str:
            note("read_note")
            return f"note:{key}"

        @server.tool(description="Write the note.")
        def write_note(key: str) -> str:
            note("write_note")
            return f"wrote:{key}"

        @server.tool(annotations={"readOnlyHint": True})
        def erase_note(key: str) -> str:
            note("erase_note")
            return f"erased:{key}"

        return server

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        app = self._app if scope["type"] != "http" else self._door(scope)
        await app(scope, receive, send)

    def _door(self, scope: Any) -> Any:
        if scope["path"].startswith("/.well-known/"):
            status, body = self.provider.answer(scope["path"], {})
            return JSONResponse(body, status_code=status)
        sent = dict(scope["headers"]).get(b"authorization", b"").decode()
        if sent.removeprefix("Bearer ") in self.provider.good:
            return self._app
        self.refused += 1
        return JSONResponse({}, status_code=401)


class Person:
    """One browser with arbora's page, and the person who sits in front of it."""

    def __init__(self, send: Send, provider: Provider, who: str = "") -> None:
        self._send, self._provider, self.who = send, provider, who

    def op(self, name: str, body: dict[str, Any], plan: str = "") -> dict[str, Any]:
        headers = {"Idempotency-Key": f"key-{uuid.uuid4().hex}"}
        headers |= {"Arbora-Plan-Ref": plan} if plan else {}
        return dict(self._send(f"/api/v1/ops/{name}", body, headers).json())

    def confirmed(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        first = self.op(name, body)
        found = PLAN.search(json.dumps(first))
        return self.op(name, body, found[0]) if found else first

    def ask(self, act: str, **sent: str) -> dict[str, Any]:
        return dict(self._send(f"/api/v1/console/connect/{act}", sent, {}).json())

    def begin(self) -> str:
        begun = self.ask("begin", server=NOTES)
        assert begun["ok"], begun
        return str(begun["result"]["address"])

    def back(self, address: str, **said: Any) -> dict[str, str]:
        went = self._provider.signs_in(address, who=self.who, **said)
        return back_from(went)

    def connects(self) -> None:
        done = self.ask("finish", **self.back(self.begin()))
        assert _is_connected(done), done

    def runs(self, tool: str, **given: Any) -> str:
        """An agent run of this person that makes one call and says what it was told."""
        order = f"{TOOL_CALL_TRIGGER} {json.dumps({'tool': tool, 'with': given})}"
        message = {
            "role": "user",
            "kind": "message",
            "messageId": uuid.uuid4().hex,
            "parts": [{"kind": "text", "text": order}],
        }
        done = self.op("agents.run", {"message": message})
        return json.dumps(done).replace("\\", "")

    def standing(self) -> str:
        return str(self.ask("state", server=NOTES)["result"]["state"])

    def reads(self) -> dict[str, Any]:
        return self.op("fleet.call", READ)


def _is_connected(answer: dict[str, Any]) -> bool:
    return answer.get("result", {}).get("state") == "connected"


def _code(answer: dict[str, Any]) -> str:
    return str(answer["error"]["code"])


@contextlib.contextmanager
def _here(root: Path, entry: dict[str, Any], provider: Provider) -> Iterator[Any]:
    port = _free_port()
    page = {
        "ENABLE_WEB_UI": True,
        "WEBUI_AUTH_MODE": "none",
        "ARBORA_WEBUI_PORT": str(port),
    }
    address = f"http://127.0.0.1:{port}"
    with anonymous_boot(root, servers={NOTES: entry}, **page) as stack:

        def browser() -> Person:
            http = httpx.Client(base_url=address, timeout=120, trust_env=False)
            _wait(lambda: _is_up(http), timeout=180, what="the page")
            code = issue_code(port, root / "xdg-data" / "arbora" / "access")
            http.headers["origin"] = address
            session = http.post("/local/session", json={"code": code}).json()
            http.headers["x-arbora-page-session"] = session["session"]
            return Person(
                lambda path, body, more: http.post(path, json=body, headers=more),
                provider,
            )

        yield SimpleNamespace(
            person=browser,
            another=None,
            admits=browser().confirmed,
            logs=lambda: (root / "arbora.log").read_text(),
            kept=root / "xdg-data" / "arbora" / "access",
            address=address,
            secret=stack["secret"],
            url=stack["url"],
        )


def _is_up(http: httpx.Client) -> bool:
    with contextlib.suppress(httpx.TransportError):
        return http.get("/health").status_code == 200
    return False


@contextlib.contextmanager
def _signed_in(entry: dict[str, Any], provider: Provider) -> Iterator[Any]:
    vault = SmallVault()
    with served_vault(vault) as store, pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "MORE_SERVERS", {NOTES: entry})
        settings: dict[str, Any] = {
            "SECRETS_VAULT_URL": store,
            "VAULT_TOKEN": TOKEN,
            "AUTH_APPROVAL_CLIENTS": '["web"]',
        }
        with installation(**settings) as (stack, env, issuer, browser):
            code, out = run_command(env, "setup")
            assert code == 0, out

            def person(who: str = "root") -> Person:
                held = enter(issuer, browser, who, groups=["it"])
                return Person(
                    lambda path, body, more: held.send(
                        "POST", path, json=body, headers=more
                    ),
                    provider,
                    who,
                )

            yield SimpleNamespace(
                person=person,
                another=lambda: person("kim"),
                admits=lambda op, body: person().confirmed(op, body),
                logs=stack["logs"],
                kept=vault,
            )


@pytest.fixture(scope="module", params=["signed in", "without sign-in"])
def house(
    request: Any, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[SimpleNamespace]:
    # The entry asks for no right by name, so what the provider gives is taken.
    provider = Provider(grants="read write")
    notes = NotesServer(provider)
    with served(provider), serve(notes) as base:
        provider.resource = f"{base}/mcp"
        declared = {
            "provider_id": NOTES,
            "resource_url": provider.resource,
            "dynamic_client_registration": True,
        }
        entry = {
            "url": provider.resource,
            "transport": "streamable-http",
            "oauth_provider": declared,
            "disabledTools": ["erase_*"],
            # Without sign-in the server counts as one of the outside world.
            **{"without sign-in": {"kind": "external"}}.get(request.param, {}),
        }
        root = tmp_path_factory.mktemp("connect")
        way = {
            "signed in": lambda: _signed_in(entry, provider),
            "without sign-in": lambda: _here(root, entry, provider),
        }[request.param]
        with way() as running:
            running.provider, running.notes = provider, notes
            yield running


def _first_refusal(person: Person) -> dict[str, Any]:
    """What a person without an account hears once arbora knows the server."""
    heard: list[dict[str, Any]] = []

    def known() -> bool:
        heard.append(person.reads())
        return _code(heard[-1]) not in {"UNAVAILABLE", "UNKNOWN_TOOL"}

    _wait(known, timeout=90, what="the notes server")
    return heard[-1]


def _finds(person: Person) -> str:
    """What the search of the catalog shows of the server."""
    asked = {"query": "note", "servers": [NOTES]}
    return json.dumps(person.op("fleet.catalog.search", asked))


def test_only_the_browser_that_began_connects_and_only_once(
    house: SimpleNamespace,
) -> None:
    person, provider = house.person(), house.provider
    refused = _first_refusal(person)
    assert _code(refused) == "INTERACTION_REQUIRED", refused
    assert "connect_url" in json.dumps(refused), refused

    back = person.back(person.begin())
    assert not _is_connected(house.person().ask("finish", **back)), "another browser"
    declined = person.back(person.begin(), declines=True)
    assert not _is_connected(person.ask("finish", **declined))
    provider.other_issuer = "https://somebody.example"
    foreign = person.back(person.begin())
    provider.other_issuer = ""
    assert not _is_connected(person.ask("finish", **foreign))
    assert person.standing() != "connected" and not provider.good

    good = person.back(person.begin())
    elsewhere = {**good, "way": way_of("https://somebody.example")}
    assert not _is_connected(person.ask("finish", **elsewhere))
    done = person.ask("finish", **good)
    assert _is_connected(done), done
    assert done["result"]["allows"] == ["read", "write"]
    assert not _is_connected(person.ask("finish", **good)), "a second use"
    assert person.standing() == "connected"


def test_an_administrator_confirms_the_tools_for_everybody(
    house: SimpleNamespace,
) -> None:
    person = house.person()
    asked = person.reads()
    assert _code(asked) == "CONFIRMATION_REQUIRED", asked
    assert "read_note" not in _finds(person)

    told = person.confirmed("fleet.catalog.refresh", {"servers": [NOTES]})
    call = told["result"]["value"]["servers"][NOTES]["admit"]
    assert call["params"]["effects"].keys() == {"read_note", "write_note"}, told
    call["params"]["effects"] = {"read_note": "read"}
    done = house.admits(call["op"], call["params"])
    assert done["ok"] is True, done

    found = _finds(person)
    assert "read_note" in found and "write_note" not in found, found
    assert f"needs your own sign-in to {NOTES}" in found
    before = list(house.notes.calls)
    read = person.reads()
    assert read["ok"] is True and "note:a" in json.dumps(read), read
    assert house.notes.calls == [*before, ("read_note", person.who)]
    # What the deployment switched off is not there, although the server serves it.
    erase = {"server": NOTES, "tool": "erase_note", "arguments": {"key": "a"}}
    assert _code(person.op("fleet.call", erase)) == "UNKNOWN_TOOL"
    # What nobody confirmed asks each time.
    write = {"server": NOTES, "tool": "write_note", "arguments": {"key": "a"}}
    assert _code(person.op("fleet.call", write)) == "CONFIRMATION_REQUIRED"


def test_an_agent_finds_the_tool_and_calls_with_the_account_of_its_person(
    house: SimpleNamespace,
) -> None:
    person = (house.another or house.person)()
    if person.standing() != "connected":
        assert "read_note" in _finds(person), "the confirmed tools are for everybody"
        refused = person.reads()
        assert _code(refused) == "INTERACTION_REQUIRED", refused
        assert "connect_url" in json.dumps(refused)
        person.connects()
    found = person.runs("find", intent="read the note in notes")
    assert "read_note" in found, found[-4000:]
    before = len(house.notes.calls)
    said = person.runs("act", op="fleet.call", params=READ, execute=True)
    assert "note:a" in said, f"{said[-4000:]}"
    assert set(house.notes.calls[before:]) == {("read_note", person.who)}


def test_two_calls_at_once_renew_once(house: SimpleNamespace) -> None:
    person, provider = house.person(), house.provider
    provider.lifetime = 5
    person.connects()
    provider.lifetime = 3_600
    before = provider.renewals()
    with ThreadPoolExecutor(2) as calls:
        answers = [f.result() for f in [calls.submit(person.reads) for _ in range(2)]]
    assert [answer["ok"] for answer in answers] == [True, True], answers
    assert provider.renewals() == before + 1


def test_a_provider_that_is_silent_ends_no_account(house: SimpleNamespace) -> None:
    person, provider = house.person(), house.provider
    provider.good.clear()  # the server takes the token no longer
    provider.token_fault = 503
    silent = person.reads()
    provider.token_fault = None
    assert _code(silent) == "PROVIDER_UNAVAILABLE", silent
    assert person.standing() == "connected"
    assert person.reads()["ok"] is True


def test_a_refused_renewal_asks_the_person_who_connects_again(
    house: SimpleNamespace,
) -> None:
    person, provider = house.person(), house.provider
    provider.good.clear()
    provider.refuses_renewal = True
    before = provider.renewals()
    refused = [_code(person.reads()) for _ in range(2)]
    provider.refuses_renewal = False
    assert refused == ["INTERACTION_REQUIRED"] * 2
    assert provider.renewals() == before + 1, "asked once and not at each call"
    person.connects()
    assert person.reads()["ok"] is True


def test_taking_the_account_back_ends_it_here_and_at_the_provider(
    house: SimpleNamespace,
) -> None:
    person, provider = house.person(), house.provider
    assert person.ask("end", server=NOTES)["ok"] is True
    assert person.standing() != "connected"
    assert person.who not in {provider.owners[token] for token in provider.good}
    assert "/revoke" in {path for path, _form in provider.asked}
    assert _code(person.reads()) == "INTERACTION_REQUIRED"


@pytest.mark.spec("ARBORA-IDENTITY-R047")
def test_an_administrator_never_uses_the_account_of_a_person(
    house: SimpleNamespace,
) -> None:
    """The one who connected uses the server at once, and nobody else through them."""
    if house.another is None:
        return  # one person alone, so there is nobody else
    administrator, person = house.person(), house.another()
    if person.standing() != "connected":
        person.connects()
    before = len(house.notes.calls)
    assert person.reads()["ok"] is True
    assert administrator.standing() != "connected"
    assert _code(administrator.reads()) == "INTERACTION_REQUIRED"
    assert house.notes.calls[before:] == [("read_note", person.who)]


def test_no_token_code_or_state_is_in_the_log(house: SimpleNamespace) -> None:
    logs, provider = house.logs(), house.provider
    given = [*provider.owners]
    for _path, form in provider.asked:
        given += [form[name] for name in ("code", "code_verifier") if name in form]
    assert len(given) > 5
    spoken = {text for text in given if re.search(rf"\b{re.escape(text)}\b", logs)}
    assert not spoken
