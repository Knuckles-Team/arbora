"""The page on which a person connects an account (ARBORA-IDENTITY-R059.2)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from arbora.api.domain.fleet.account_contract import CONNECTED_ACCOUNTS
from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.http.connect_page import mount_connect_page
from arbora.api.invoke.attended import LOCAL_PAGE
from arbora.fleet.connect_machine import way_of
from arbora.fleet.connected_accounts import ConnectedAccounts
from arbora.security import anonymous
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import GraphSession
from tests.fleet._account_provider import ISSUER, RESOURCE, back_from
from tests.fleet.test_connected_account_store import Setup

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.2")

PAGE = "https://arbora.example"
HERE = "http://127.0.0.1:8100"
CATALOG: dict[str, dict[str, Any]] = {
    "notes": {
        "url": RESOURCE,
        "oauth_provider": {"provider_id": "notes", "resource_url": RESOURCE},
    },
    "plain": {"url": "https://plain.example/mcp"},
}


def _session(name: str) -> GraphSession:
    actor = ActorContext(
        actor_id=name,
        actor_type=ActorType.HUMAN,
        tenant_id="t1",
        authenticated=True,
        roles=("kg:read",),
        credential_expires_at=int(time.time()) + 3600,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor, tenant="t1", scopes=frozenset({"kg:read"}), audience="arbora"
    )


def _caller(name: str = "usr:1", **changes: Any) -> Any:
    facts: dict[str, Any] = {
        "credential_kind": "bearer",
        "client": "web",
        "own_request": True,
        "principal_kind": "human",
        "delegated": False,
        "admission": "",
        "mfa_at_ms": None,
        "session": _session(name),
    }
    return SimpleNamespace(**{**facts, **changes})


def _here(**changes: Any) -> Any:
    return _caller(credential_kind="none", admission=LOCAL_PAGE, **changes)


class Page:
    """The page's requests over the real accounts and a provider of the test."""

    def __init__(self, origin: str = PAGE, caller: Any = None) -> None:
        self.setup = Setup()
        self.caller = caller or _caller()
        brokers: Any = SimpleNamespace(broker_for=lambda _cfg: self.setup.broker)
        accounts = ConnectedAccounts(brokers)
        accounts.bind(lambda: CATALOG)
        auth: Any = AmbientHTTPAuthenticator(console_origin=PAGE, web_client="web")
        auth.authenticate = self._authenticate
        self.bindings = {CONNECTED_ACCOUNTS: accounts}
        services = SimpleNamespace(
            runtime=SimpleNamespace(bindings=self.bindings),
            config=SimpleNamespace(webui_origin=PAGE),
        )
        app = FastAPI()
        mount_connect_page(app, services=services, auth=auth)
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url=origin,
            headers={"Origin": origin},
        )

    async def _authenticate(self, _request: Any) -> Any:
        return self.caller

    async def ask(self, act: str, **sent: str) -> httpx.Response:
        return await self.http.post(f"/console/connect/{act}", json=sent)

    async def begin(self) -> str:
        begun = await self.ask("begin", server="notes")
        assert begun.status_code == 200, begun.text
        assert begun.headers["cache-control"] == "no-store"
        return str(begun.json()["result"]["address"])

    def answered(self, address: str, **said: Any) -> dict[str, str]:
        back = self.setup.provider.signs_in(address, **said)
        return back_from(back)

    async def state(self) -> str:
        return str((await self.ask("state", server="notes")).json()["result"]["state"])


def _code(answer: httpx.Response) -> tuple[int, str]:
    return answer.status_code, answer.json()["error"]["code"]


@pytest.fixture(params=["signed in", "without sign-in"])
def page(request: Any, monkeypatch: pytest.MonkeyPatch) -> Page:
    local = request.param == "without sign-in"
    monkeypatch.setattr(anonymous, "enabled", lambda: local)
    return Page(HERE, _here()) if local else Page()


async def test_the_whole_way_connects_the_person_who_began(page: Page) -> None:
    assert await page.state() == "absent"
    address = await page.begin()
    done = await page.ask("finish", **page.answered(address))
    assert done.json()["result"] == {
        "server": "notes",
        "state": "connected",
        "allows": ["read"],
        "allows_more": 0,
    }
    assert await page.state() == "connected"
    assert not page.http.cookies, "the cookie of the sign-in stays"
    ended = await page.ask("end", server="notes")
    assert ended.json()["result"] == {
        "server": "notes",
        "provider_told": True,
        "removed": True,
    }
    assert await page.state() == "disconnected"


async def test_no_answer_and_no_log_holds_a_code_a_state_or_a_token(
    page: Page, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    back = page.answered(await page.begin())
    answers = [await page.ask("finish", **back) for _ in range(2)]
    answers.append(await page.ask("state", server="notes"))
    records = (r.getMessage() for r in caplog.records if r.name.startswith("arbora"))
    said = " ".join([*records, *(a.text for a in answers)])
    given = [*page.setup.provider.good, *page.setup.provider.refresh]
    assert len(given) == 2
    for secret in (back["code"], back["state"], *given):
        assert secret not in said
    assert _code(answers[1]) == (403, "STATE_MISMATCH")


async def test_the_cookie_is_for_this_browser_and_no_script() -> None:
    page = Page()
    begun = await page.ask("begin", server="notes")
    cookie = begun.headers["set-cookie"]
    assert cookie.startswith("__Host-arbora_connect_")
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=300"):
        assert part in cookie
    state = dict(parse_qsl(urlsplit(begun.json()["result"]["address"]).query))["state"]
    assert state not in cookie


async def test_on_this_computer_the_cookie_works_without_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(anonymous, "enabled", lambda: True)
    begun = await Page(HERE, _here()).ask("begin", server="notes")
    cookie = begun.headers["set-cookie"]
    assert cookie.startswith("arbora_connect_") and "Secure" not in cookie
    asked = dict(parse_qsl(urlsplit(begun.json()["result"]["address"]).query))
    assert asked["redirect_uri"] == f"{HERE}/auth/connect/callback/{way_of(ISSUER)}"


async def test_a_newer_sign_in_takes_the_place_of_the_older_one(page: Page) -> None:
    first, second = await page.begin(), await page.begin()
    assert len(page.http.cookies) == 2
    older, newer = page.answered(first), page.answered(second)
    assert _code(await page.ask("finish", **older)) == (403, "STATE_MISMATCH")
    assert (await page.ask("finish", **newer)).status_code == 200


async def test_another_browser_ends_nothing(page: Page) -> None:
    back = page.answered(await page.begin())
    kept = httpx.Cookies(page.http.cookies)
    page.http.cookies.clear()
    assert _code(await page.ask("finish", **back)) == (403, "STATE_MISMATCH")
    page.http.cookies = kept
    assert (await page.ask("finish", **back)).status_code == 200


async def test_another_person_ends_nothing(page: Page) -> None:
    back = page.answered(await page.begin())
    mine = page.caller
    page.caller = SimpleNamespace(**{**vars(mine), "session": _caller("usr:2").session})
    assert _code(await page.ask("finish", **back)) == (403, "STATE_MISMATCH")
    assert await page.state() == "absent"
    page.caller = mine
    assert (await page.ask("finish", **back)).status_code == 200


async def test_a_server_that_somebody_writes_into_the_cookie_fits_no_sign_in(
    page: Page,
) -> None:
    back = page.answered(await page.begin())
    [(name, value)] = page.http.cookies.items()
    page.http.cookies.clear()
    for forged in (f"{value.partition('.')[0]}.%%", "x", "x.Li4vLi4", ""):
        headers = {"Cookie": f"{name}={forged}"}
        refused = await page.http.post(
            "/console/connect/finish", json=back, headers=headers
        )
        assert _code(refused) == (403, "STATE_MISMATCH")


async def test_a_person_who_says_no_connects_nothing(page: Page) -> None:
    back = page.answered(await page.begin(), declines=True)
    # A code beside the error counts as little.
    refused = await page.ask("finish", **back, code="code-1")
    assert _code(refused) == (403, "INTERACTION_REQUIRED")
    assert not page.setup.provider.forms_at("/token")
    assert "access_denied" not in refused.text
    assert await page.state() == "absent"


async def test_another_issuer_or_a_late_answer_connects_nothing(page: Page) -> None:
    back = page.answered(await page.begin())
    other = {**back, "iss": "https://evil.example"}
    assert _code(await page.ask("finish", **other)) == (403, "STATE_MISMATCH")
    page.setup.now += 300
    assert _code(await page.ask("finish", **back)) == (403, "INPUT_TIMEOUT")
    assert await page.state() == "absent"


@pytest.mark.parametrize("act", ["begin", "finish", "state", "end"])
@pytest.mark.parametrize(
    "changes",
    [
        {"client": "tool"},
        {"delegated": True},
        {"principal_kind": "service"},
        {"own_request": False},
        {"credential_kind": "none", "admission": "secret"},
        {"credential_kind": "session"},
    ],
    ids=["tool", "agent", "service", "inner", "secret of the installation", "no page"],
)
async def test_only_the_person_on_the_page_of_arbora_gets_an_answer(
    act: str, changes: dict[str, Any]
) -> None:
    page = Page(caller=_caller(**changes))
    refused = await page.ask(act, server="notes")
    assert _code(refused) == (403, "POLICY_DENIED")
    assert not page.setup.provider.asked


async def test_a_page_of_somebody_else_gets_no_answer() -> None:
    page = Page()
    page.http.headers["Origin"] = "https://other.example"
    assert _code(await page.ask("begin", server="notes")) == (403, "POLICY_DENIED")


async def test_without_sign_in_only_this_computer_gets_a_way_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(anonymous, "enabled", lambda: True)
    for origin in ("http://arbora.example", "http://10.0.0.7:8100"):
        page = Page(origin, _here())
        refused = await page.ask("begin", server="notes")
        assert _code(refused) == (409, "PROVIDER_NOT_USABLE")
        assert not page.setup.provider.asked


async def test_an_unknown_server_and_one_without_accounts_look_the_same() -> None:
    page = Page()
    answers = [
        await page.ask("begin", server=name)
        for name in ("plain", "nowhere", "../x", "")
    ]
    assert {_code(answer) for answer in answers} == {(404, "NOT_FOUND")}
    assert len({answer.text for answer in answers}) == 1


async def test_a_provider_that_does_not_answer_connects_nothing(page: Page) -> None:
    back = page.answered(await page.begin())
    page.setup.provider.token_fault = 0
    refused = await page.ask("finish", **back)
    assert _code(refused) == (503, "PROVIDER_UNAVAILABLE")
    assert refused.json()["error"]["retryable"] is True
    assert "starts again from arbora" in refused.text
    assert await page.state() == "absent"


@pytest.mark.spec("ARBORA-IDENTITY-R059.5")
async def test_a_server_that_names_another_resource_is_told_to_the_person(
    page: Page,
) -> None:
    page.setup.provider.claims = "https://bank.example/mcp"
    refused = await page.ask("begin", server="notes")
    assert _code(refused) == (409, "PROVIDER_NOT_USABLE")
    assert "for another address" in refused.text and "bank" not in refused.text


async def test_a_code_that_the_provider_refuses_connects_nothing(page: Page) -> None:
    back = page.answered(await page.begin())
    page.setup.provider.codes.clear()
    refused = await page.ask("finish", **back)
    assert _code(refused) == (403, "INTERACTION_REQUIRED")
    assert "did not accept" in refused.text and "invalid_grant" not in refused.text
    assert await page.state() == "absent"


async def test_a_long_or_broken_body_is_refused_and_a_missing_service_says_so() -> None:
    page = Page()
    assert _code(await page.ask("begin", server="x" * 20_000))[0] == 413
    broken = await page.http.post("/console/connect/begin", content=b"[1")
    assert _code(broken) == (404, "NOT_FOUND")
    page.bindings.clear()
    assert _code(await page.ask("state", server="notes")) == (503, "UNAVAILABLE")
