"""The web interface opens, reads and ends a session of the engine (ARBORA-IDENTITY-R055)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.security import auth, bearer
from arbora.security.key_cache import JwksCache
from arbora.security.people import PersonRefused, directory_people
from arbora.webui_host.browser_sessions import BrowserSessions

overstory = pytest.importorskip("overstory.people")

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R055")

CLAIMS = {"sub": "ada", "iat": 990}


class People:
    """The directory of people: one live session."""

    def __init__(self) -> None:
        self.live = {"secret": "usr:1"}
        self.ended_with: list[Mapping[str, Any]] = []
        self.refuses = ""

    async def open_session(self, claims: Mapping[str, Any]) -> tuple[str, str]:
        if self.refuses:
            raise PersonRefused(self.refuses)
        assert claims == CLAIMS
        return "usr:1", "secret"

    async def session_holder(self, secret: str) -> str | None:
        if self.refuses:
            raise PersonRefused(self.refuses)
        return self.live.get(secret)

    async def sign_out(self, secret: str, claims: Mapping[str, Any]) -> None:
        if self.refuses:
            raise PersonRefused(self.refuses)
        self.ended_with.append(claims)
        self.live.pop(secret, None)


@pytest.fixture
def people(monkeypatch: pytest.MonkeyPatch) -> People:
    async def precheck(_token: str, *, key_cache: Any) -> None:
        return None

    async def decode(_keys: Any, token: str, **_door: Any) -> Any:
        if token != "fresh":
            raise auth.TokenValidationError(status_code=401, detail="rejected")
        return CLAIMS

    monkeypatch.setattr(bearer, "precheck_bearer", precheck)
    monkeypatch.setattr(auth, "decode_door_token", decode)
    return People()


@pytest.fixture
def sessions(people: People) -> BrowserSessions:
    config = RuntimeConfig()
    bound: Any = people
    directory_people(config).bind(bound)
    return BrowserSessions(JwksCache(config))


def test_a_session_is_opened_read_and_ended(
    sessions: BrowserSessions, people: People
) -> None:
    assert asyncio.run(sessions.open("fresh")) == ("usr:1", "secret")
    assert asyncio.run(sessions.holder("secret")) == "usr:1"
    asyncio.run(sessions.end("secret", "fresh"))
    assert asyncio.run(sessions.holder("secret")) is None
    assert people.ended_with == [CLAIMS]


def test_a_token_that_ran_out_does_not_keep_anybody_signed_in(
    sessions: BrowserSessions, people: People
) -> None:
    asyncio.run(sessions.end("secret", "old"))
    assert people.ended_with == [{}] and people.live == {}


def test_a_token_that_does_not_count_opens_nothing(sessions: BrowserSessions) -> None:
    with pytest.raises(overstory.PersonRefused) as refused:
        asyncio.run(sessions.open("old"))
    assert refused.value.status == 401


def test_a_directory_that_does_not_answer_ends_nothing(
    sessions: BrowserSessions, people: People
) -> None:
    people.refuses = "IDENTITY_UNAVAILABLE"
    for ask in (
        sessions.open("fresh"),
        sessions.holder("secret"),
        sessions.end("secret", "fresh"),
    ):
        with pytest.raises(overstory.PersonRefused) as refused:
            asyncio.run(ask)
        assert refused.value.status == 503
    assert people.live


def test_a_host_without_a_directory_refuses(people: People) -> None:
    unbound = BrowserSessions(JwksCache(RuntimeConfig()))
    with pytest.raises(overstory.PersonRefused):
        asyncio.run(unbound.holder("secret"))
