"""A fresh sign-in proves one decision, once, in one browser (ARBORA-IDENTITY-R049)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.federated import (
    BroughtStarts,
    FederatedRefused,
    Federation,
    is_fresh_state,
)
from arbora.identity.fresh_flow import (
    FRESH_CALLBACK,
    FreshClient,
    FreshFlow,
    FreshFlowRefused,
    cookie_digest,
    fresh_client,
)
from arbora.identity.fresh_sign_in import (
    FreshBinding,
    FreshSignInRefused,
    RequiredMethods,
)
from arbora.identity.oidc_transport import Exchanged, pkce_challenge
from arbora.identity.sign_in_checks import SignInMisconfigured

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R049")

ISSUER = "https://idp.example/realm"
NOW = 1_800_000_000.0
COOKIE, OTHER = "browser-one", "browser-two"


class _Seals:
    """Entries for one use, as the engine keeps login states."""

    def __init__(self) -> None:
        self.held: dict[str, tuple[str, str]] = {}

    async def put(self, name: str, nonce: str, content: str, ttl_ms: int) -> None:
        assert name not in self.held and 0 < ttl_ms <= 600_000
        self.held[name] = (nonce, content)

    async def take(self, name: str) -> tuple[str, str] | None:
        return self.held.pop(name, None)


class _Provider:
    """A provider that signs in whoever comes and answers with ``claims``."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.challenge = ""
        self.exchanged = 0

    async def authorization_endpoint(self, issuer: str) -> str:
        assert issuer == ISSUER
        return ISSUER + "/authorize"

    async def exchange(self, issuer: str, **given: str) -> Exchanged:
        self.exchanged += 1
        if pkce_challenge(given["verifier"]) != self.challenge:
            raise PermissionError("the provider refused the code")
        assert given["redirect_uri"] == "https://arbora.example" + FRESH_CALLBACK
        return Exchanged("raw", dict(self.claims))

    def signs_in(self, url: str, **changes: Any) -> dict[str, str]:
        """The query that the browser brings back."""
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert (asked["prompt"], asked["max_age"]) == ("login", "0")
        self.challenge = asked["code_challenge"]
        given = {
            "iss": ISSUER,
            "sub": "alice",
            "aud": "web",
            "exp": NOW + 300,
            "iat": NOW,
            "auth_time": int(NOW),
            "nonce": asked["nonce"],
            **changes,
        }
        self.claims = {k: v for k, v in given.items() if v is not None}
        return {"state": asked["state"], "code": "once"}


class _World:
    """One request for approval, one person, one provider."""

    def __init__(self, required: RequiredMethods | None = None) -> None:
        self.now, self.shown = NOW, "digest-of-what-the-page-shows"
        self.seals, self.provider = _Seals(), _Provider()
        client = FreshClient(
            "corp", ISSUER, "web", "https://arbora.example", lambda: "minted"
        )
        self.flow = FreshFlow(
            self.seals,
            cast(Any, self.provider),
            client,
            required=required,
            clock=lambda: self.now,
        )

    def binding(self, cookie: str = COOKIE) -> Any:
        return FreshBinding(
            purpose="approve",
            tenant="acme",
            reference="item-1",
            shown_digest=self.shown,
            person="usr:1",
            provider="corp",
            subject="alice",
            cookie_sha256=cookie_digest(cookie),
            started_at_ms=int(NOW * 1000),
        )

    async def binding_of(
        self, purpose: str, reference: str, cookie: str, started: int
    ) -> FreshBinding:
        said = (purpose, reference, started)
        assert said == ("approve", "item-1", int(NOW * 1000))
        found: FreshBinding = self.binding()
        assert found.cookie_sha256 == cookie
        return found

    async def answer(self, **changes: Any) -> Any:
        url = await self.flow.start(self.binding(), COOKIE)
        return self.provider.signs_in(url, **changes)

    async def proof(self, **changes: Any) -> str:
        query = await self.answer(**changes)
        _, proof = await self.flow.complete(query, COOKIE, self.binding_of)
        return proof


def _run(test: Callable[[], Awaitable[None]]) -> None:
    async def body() -> None:
        await test()

    asyncio.run(body())


def test_one_sign_in_gives_one_proof_for_one_use() -> None:
    async def test() -> None:
        world = _World()
        proof = await world.proof()
        found = await world.flow.spend(proof, COOKIE, world.binding())
        assert (found.subject, found.auth_time_ms) == ("alice", int(NOW * 1000))
        with pytest.raises(FreshFlowRefused, match="FRESH_SIGN_IN_SPENT"):
            await world.flow.spend(proof, COOKIE, world.binding())
        assert not world.seals.held

    _run(test)


def test_an_answer_counts_once_and_only_in_the_browser_that_asked() -> None:
    async def test() -> None:
        world = _World()
        query = await world.answer()
        for cookie in (OTHER, ""):
            with pytest.raises(FreshFlowRefused, match="FRESH_SIGN_IN_SPENT"):
                await world.flow.complete(query, cookie, world.binding_of)
        assert world.provider.exchanged == 0
        await world.flow.complete(query, COOKIE, world.binding_of)
        with pytest.raises(FreshFlowRefused, match="FRESH_SIGN_IN_SPENT"):
            await world.flow.complete(query, COOKIE, world.binding_of)
        assert world.provider.exchanged == 1

    _run(test)


def test_a_proof_is_for_its_browser() -> None:
    async def test() -> None:
        world = _World()
        proof = await world.proof()
        with pytest.raises(FreshFlowRefused):
            await world.flow.spend(proof, OTHER, world.binding())
        assert await world.flow.spend(proof, COOKIE, world.binding())

    _run(test)


def test_a_request_that_changed_is_not_confirmed() -> None:
    async def test() -> None:
        world = _World()
        query = await world.answer()
        world.shown = "another content"
        with pytest.raises(FreshSignInRefused):
            await world.flow.complete(query, COOKIE, world.binding_of)
        again = _World()
        proof = await again.proof()
        again.shown = "another content"
        with pytest.raises(FreshSignInRefused, match="changed"):
            await again.flow.spend(proof, COOKIE, again.binding())

    _run(test)


def test_the_age_of_the_sign_in_counts_at_the_decision() -> None:
    async def test() -> None:
        world = _World()
        query = await world.answer()
        world.now = NOW + 290
        _, proof = await world.flow.complete(query, COOKIE, world.binding_of)
        world.now = NOW + 301
        with pytest.raises(FreshSignInRefused, match="auth_time_old"):
            await world.flow.spend(proof, COOKIE, world.binding())
        assert not world.seals.held

    _run(test)


@pytest.mark.parametrize(
    "changes",
    [
        {"auth_time": None},
        {"auth_time": int(NOW) - 6},
        {"auth_time": int(NOW) - 240},
        {"auth_time": int(NOW) - 3600},
        {"auth_time": int(NOW) + 6},
        {"auth_time": str(int(NOW))},
        {"sub": "mallory"},
    ],
)
def test_a_sign_in_that_is_not_fresh_or_not_the_persons_proves_nothing(
    changes: Mapping[str, Any],
) -> None:
    async def test() -> None:
        world = _World()
        with pytest.raises(FreshSignInRefused):
            await world.proof(**changes)
        assert not world.seals.held

    _run(test)


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://other.example"},
        {"aud": "another-client"},
        {"nonce": "another"},
        {"exp": NOW - 1},
    ],
)
def test_a_token_for_something_else_is_refused(changes: Mapping[str, Any]) -> None:
    async def test() -> None:
        world = _World()
        with pytest.raises(FreshFlowRefused, match="FRESH_SIGN_IN_REFUSED"):
            await world.proof(**changes)
        assert not world.seals.held

    _run(test)


def test_a_cancelled_sign_in_confirms_nothing_and_says_so() -> None:
    async def test() -> None:
        world = _World()
        query = await world.answer()
        cancelled = {"state": query["state"], "error": "access_denied"}
        with pytest.raises(FreshFlowRefused) as refused:
            await world.flow.complete(cancelled, COOKIE, world.binding_of)
        assert "Nothing was confirmed" in refused.value.sentence
        with pytest.raises(FreshFlowRefused, match="FRESH_SIGN_IN_SPENT"):
            await world.flow.complete(query, COOKIE, world.binding_of)

    _run(test)


def test_the_start_belongs_to_the_browser_of_the_page() -> None:
    async def test() -> None:
        world = _World()
        with pytest.raises(ValueError, match="another browser"):
            await world.flow.start(world.binding(), OTHER)

    _run(test)


@pytest.mark.parametrize("moved", [-6, 6])
def test_the_start_is_the_click_and_not_the_moment_of_the_page(moved: int) -> None:
    async def test() -> None:
        world = _World()
        world.now = NOW + moved
        with pytest.raises(ValueError, match="asks to sign in"):
            await world.flow.start(world.binding(), COOKIE)

    _run(test)


def test_an_account_of_another_provider_can_not_confirm_here() -> None:
    async def test() -> None:
        world = _World()
        other = replace(world.binding(), provider="elsewhere")
        with pytest.raises(FreshFlowRefused, match="OTHER_PROVIDER"):
            await world.flow.start(other, COOKIE)
        assert not world.seals.held
        query = await world.answer()

        async def moved(*_given: Any) -> FreshBinding:
            return other

        with pytest.raises(FreshFlowRefused, match="OTHER_PROVIDER"):
            await world.flow.complete(query, COOKIE, moved)
        assert not world.seals.held

    _run(test)


def test_neither_callback_takes_a_state_of_the_other() -> None:
    async def test() -> None:
        world = _World()
        query = await world.answer()
        assert is_fresh_state(query["state"])
        ordinary = Federation.__new__(Federation)
        ordinary._oidc = {"corp": cast(Any, object())}
        ordinary._audit = lambda _entry: None
        with pytest.raises((FederatedRefused, IdentityUnavailable)):
            await ordinary.oidc_complete(query, BroughtStarts(lambda _name: COOKIE))
        assert len(world.seals.held) == 1
        plain = {"state": "corp.abc", "code": "once"}
        assert not is_fresh_state(plain["state"])
        with pytest.raises(FreshFlowRefused, match="FRESH_SIGN_IN_SPENT"):
            await world.flow.complete(plain, COOKIE, world.binding_of)
        assert len(world.seals.held) == 1

    _run(test)


def _config(origin: str) -> RuntimeConfig:
    config = RuntimeConfig()
    config.webui_origin, config.auth_jwt_issuer = origin, ISSUER
    return config


def test_the_page_lives_where_people_open_arbora(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    monkeypatch.delenv("WEBUI_OIDC_ISSUER", raising=False)
    monkeypatch.setenv("MCP_PUBLIC_BASE_URL", "https://tools.example/mcp")
    config = _config("https://arbora.example")
    client = fresh_client(config)
    assert client.redirect_uri == "https://arbora.example" + FRESH_CALLBACK
    assert client.issuer == ISSUER
    alone = fresh_client(_config(""))
    assert alone.redirect_uri == "https://tools.example" + FRESH_CALLBACK


def test_the_browser_and_the_directory_have_one_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    monkeypatch.setenv("WEBUI_OIDC_ISSUER", "https://other.example")
    with pytest.raises(SignInMisconfigured, match="WEBUI_OIDC_ISSUER and AUTH_JWT_"):
        fresh_client(_config("https://arbora.example"))


@pytest.mark.parametrize("missing", ["WEBUI_ORIGIN", "WEBUI_OIDC_CLIENT_ID"])
def test_a_missing_setting_is_named(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MCP_PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("WEBUI_OIDC_CLIENT_ID", raising=False)
    origin = "" if missing == "WEBUI_ORIGIN" else "https://arbora.example"
    with pytest.raises(SignInMisconfigured, match=missing):
        fresh_client(_config(origin))
