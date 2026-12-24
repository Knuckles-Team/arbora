"""One read of the person serves one request, and only its decisions made right away."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from arbora.security import person_reading
from arbora.security.actor_context import ActorContext, ActorType
from arbora.security.people import DirectoryPeople, PersonRefused
from arbora.security.token_age import Cutoff

from .test_people import Engine, _claims, _people
from .test_people import known_scopes as known_scopes

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.8")


class Counted(Engine):
    """The directory, with the names of the reads that reach it."""

    def __init__(self) -> None:
        super().__init__()
        self.reads: list[str] = []
        self.meanwhile: Callable[[], Awaitable[None]] | None = None

    async def cutoff(self, principal: str) -> Cutoff:
        self.reads.append("cutoff")
        return await super().cutoff(principal)

    async def linked(self, idp: str, subject: str) -> str | None:
        self.reads.append("linked")
        return await super().linked(idp, subject)

    async def current(self, principal: str) -> Any:
        self.reads.append("current")
        found = await super().current(principal)
        if self.meanwhile is not None:
            await self.meanwhile()
        return found


ONE_READ = ["current", "cutoff"]


async def _named(people: DirectoryPeople, claims: Any, scope: Any = None) -> Any:
    actor = ActorContext(
        actor_id="subject-1",
        actor_type=ActorType.HUMAN,
        roles=(),
        tenant_id="acme",
        authenticated=True,
    )
    return await people.name(actor, claims, {} if scope is None else scope)


async def _request(people: DirectoryPeople, claims: Any) -> Any:
    """What the two doors of one request do: the token's age first, then the name."""
    scope: dict[str, Any] = {}
    if await people.superseded(claims, scope):
        raise PersonRefused("TOKEN_SUPERSEDED")
    return await _named(people, {**claims, "auth_type": "jwt"}, scope)


@pytest.fixture
def engine() -> Counted:
    return Counted()


@pytest.fixture
def people(engine: Counted) -> DirectoryPeople:
    known = _people(engine)
    asyncio.run(_request(known, _claims()))
    engine.reads.clear()
    return known


def test_a_request_reads_the_person_once(
    engine: Counted, people: DirectoryPeople
) -> None:
    asyncio.run(_request(people, _claims()))
    assert sorted(engine.reads) == ONE_READ
    engine.reads.clear()
    asyncio.run(_request(people, _claims(exp=2_001)))  # a new token of a known person
    assert sorted(engine.reads) == [*ONE_READ, "linked"]


def test_requests_at_the_same_time_never_share_a_read(
    engine: Counted, people: DirectoryPeople
) -> None:
    async def three() -> None:
        await asyncio.gather(*(_request(people, _claims()) for _ in range(3)))

    asyncio.run(three())
    assert sorted(engine.reads) == ["current"] * 3 + ["cutoff"] * 3


def test_a_right_taken_while_another_request_reads_counts(
    engine: Counted, people: DirectoryPeople
) -> None:
    async def both() -> tuple[Any, Any]:
        read, go = asyncio.Event(), asyncio.Event()

        async def hold() -> None:
            read.set()
            await go.wait()

        engine.meanwhile = hold
        earlier = asyncio.ensure_future(_named(people, _claims()))
        await read.wait()
        engine.meanwhile = None
        engine.scopes["usr:1"] = ("kg:read",)
        later = await _named(people, _claims())
        go.set()
        return await earlier, later

    earlier, later = asyncio.run(both())
    assert "work:write" in earlier.roles and "work:write" not in later.roles


@pytest.mark.parametrize("why", ["token", "tenant", "wait", "used"])
def test_a_kept_read_serves_its_own_request_once(
    engine: Counted,
    people: DirectoryPeople,
    monkeypatch: pytest.MonkeyPatch,
    why: str,
) -> None:
    scope: dict[str, Any] = {}

    async def between() -> Any:
        assert not await people.superseded(_claims(), scope)
        engine.scopes["usr:1"] = ("kg:read",)
        if why == "tenant":
            monkeypatch.setattr(people, "_tenant", lambda: "other")
            return person_reading.take_for_request(
                scope, people._key(_claims()), "other"
            )
        if why == "wait":
            monkeypatch.setattr(person_reading, "RIGHT_AWAY_S", 0.0)
            await asyncio.sleep(0.01)
        if why == "used":
            assert "work:write" in (await _named(people, _claims(), scope)).roles
        claims = _claims(sid="another") if why == "token" else _claims()
        return await _named(people, claims, scope)

    found = asyncio.run(between())
    assert found is None if why == "tenant" else "work:write" not in found.roles


@pytest.mark.parametrize("part", ["cutoff", "current"])
def test_a_part_that_can_not_be_read_refuses(
    engine: Counted,
    people: DirectoryPeople,
    monkeypatch: pytest.MonkeyPatch,
    part: str,
) -> None:
    async def unreadable(_principal: str) -> Any:
        raise RuntimeError("no answer")

    monkeypatch.setattr(engine, part, unreadable)
    with pytest.raises(PersonRefused) as refused:
        asyncio.run(_request(people, _claims()))
    assert refused.value.code == "IDENTITY_UNAVAILABLE"


def test_a_sign_in_that_changes_the_roles_reads_again(
    engine: Counted, people: DirectoryPeople, monkeypatch: pytest.MonkeyPatch
) -> None:
    apply = engine.sign_in

    async def fewer(request: Any) -> dict[str, Any]:
        engine.scopes["usr:1"] = ("kg:read",)
        return await apply(request)

    monkeypatch.setattr(engine, "sign_in", fewer)
    named = asyncio.run(_request(people, _claims(iat=950, exp=2_002)))
    assert "work:write" not in named.roles and "kg:read" in named.roles


def test_a_read_from_before_the_wait_for_another_sign_in_is_dropped(
    engine: Counted, people: DirectoryPeople
) -> None:
    claims = _claims(exp=2_003)

    async def waits() -> Any:
        async with people._turn("subject-1"):
            running = asyncio.ensure_future(_request(people, claims))
            await asyncio.sleep(0.01)
            engine.scopes["usr:1"] = ("kg:read",)
        return await running

    assert "work:write" not in asyncio.run(waits()).roles


def test_work_that_goes_on_reads_the_person_at_each_step(
    engine: Counted, people: DirectoryPeople
) -> None:
    async def steps() -> None:
        assert "work:write" in (await people.standing_since("usr:1", 1_000)).scopes
        assert sorted(engine.reads) == ONE_READ
        engine.scopes["usr:1"] = ("kg:read",)
        assert (await people.standing_since("usr:1", 1_000)).scopes == ("kg:read",)

    asyncio.run(steps())
