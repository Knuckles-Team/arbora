"""One read of the person serves one request, and only its decisions made right away."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke import bootstrap
from arbora.security import person_reading
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.people import DirectoryPeople, PersonRefused
from arbora.security.token_age import Cutoff
from tests.api._support import make_verified_caller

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
        used_by=SessionUse.REQUEST,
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


@pytest.mark.spec("ARBORA-IDENTITY-R063")
def test_a_part_that_took_longer_makes_the_older_one_be_read_again(
    engine: Counted, people: DirectoryPeople, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The end of the tokens was asked for again and again; meanwhile a right went."""
    monkeypatch.setattr(person_reading, "ONE_MOMENT_S", 0.05)
    real = engine.cutoff

    waits = iter((0.15, 0))

    async def slow(principal: str) -> Cutoff:
        await asyncio.sleep(next(waits))
        engine.scopes["usr:1"] = ("kg:read",)
        return await real(principal)

    monkeypatch.setattr(engine, "cutoff", slow)
    actor = asyncio.run(_named(people, _claims()))
    assert "work:write" not in actor.roles
    # The slow one is read again too: nobody knows from which moment its answer is.
    assert sorted(engine.reads) == ["current", "current", "cutoff", "cutoff"]


@pytest.mark.spec("ARBORA-IDENTITY-R063")
def test_parts_that_stay_apart_are_no_reading(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(person_reading, "ONE_MOMENT_S", 0.0)
    times = iter(range(100))
    clock = SimpleNamespace(monotonic=lambda: float(next(times)))
    monkeypatch.setattr(person_reading, "time", clock)

    async def answer() -> str:
        return "read"

    with caplog.at_level("WARNING"):
        found = asyncio.run(person_reading.at_one_moment(answer, answer))
    assert [type(one) for one in found] == [RuntimeError, RuntimeError]
    # The log says how long it took, so an operator can tell a slow engine from a fault.
    assert "read too far apart: 3.00 s, at most 0.00 s count" in caplog.text


@pytest.mark.spec("ARBORA-IDENTITY-R063")
@pytest.mark.parametrize("slow", [0, 1], ids=["the first", "the second"])
def test_an_answer_from_before_the_moment_is_read_again(
    monkeypatch: pytest.MonkeyPatch, slow: int
) -> None:
    """Both reads end together, but one of them holds the state from long before."""
    monkeypatch.setattr(person_reading, "ONE_MOMENT_S", 0.05)
    held = {"rights": "all"}
    began: list[int] = []

    def read(number: int) -> Any:
        async def answer() -> str:
            began.append(number)
            seen = held["rights"]
            if began.count(number) == 1 and number == slow:
                await asyncio.sleep(0.1)
            elif began.count(number) == 1:
                await asyncio.sleep(0.09)
                held["rights"] = seen = "none"
            return seen

        return answer

    found = asyncio.run(person_reading.at_one_moment(read(0), read(1)))
    assert found == ["none", "none"]
    assert sorted(began) == [0, 0, 1, 1]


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


def _later(monkeypatch: pytest.MonkeyPatch) -> None:
    """From here on every decision comes after a wait."""
    monkeypatch.setattr(person_reading, "RIGHT_AWAY_S", -1.0)


def _caller(actor: Any) -> Any:
    session = SimpleNamespace(actor=actor, tenant="acme")
    make = make_verified_caller("kg:read")
    return make(principal=actor.actor_id, tenant="acme", session=session)


@pytest.fixture
def current(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The check that every operation makes directly before it acts."""
    monkeypatch.setattr(bootstrap, "session_context", lambda _session: {})
    return bootstrap.verify_current_from_session


def test_a_decision_made_right_away_reads_nothing_more(
    engine: Counted, people: DirectoryPeople, current: Any
) -> None:
    async def request() -> None:
        caller = _caller(await _named(people, _claims()))
        engine.reads.clear()
        await current(caller)

    asyncio.run(request())
    assert engine.reads == []


@pytest.mark.parametrize(
    "change",
    [
        {"scopes": {"usr:1": ("kg:read",)}},
        {"status": "disabled"},
        {"cut": Cutoff(everywhere=1_000)},
        {"fault": OSError("no answer")},
    ],
    ids=["right", "locked", "sessions", "unreadable"],
)
def test_what_a_request_does_after_a_wait_is_decided_anew(
    engine: Counted,
    people: DirectoryPeople,
    monkeypatch: pytest.MonkeyPatch,
    current: Any,
    change: dict[str, Any],
) -> None:
    async def request() -> None:
        caller = _caller(await _named(people, _claims()))
        _later(monkeypatch)
        await current(caller)  # nothing changed: it goes on
        vars(engine).update(change)
        with pytest.raises(PermissionError):
            await current(caller)

    asyncio.run(request())


def test_a_sign_out_of_the_person_ends_no_running_work(
    engine: Counted,
    people: DirectoryPeople,
    monkeypatch: pytest.MonkeyPatch,
    current: Any,
) -> None:
    async def request() -> None:
        caller = _caller(await _named(people, _claims()))
        _later(monkeypatch)
        engine.cut = Cutoff(tokens=1_000)
        await current(caller)

    asyncio.run(request())


def test_a_call_that_waited_for_its_connector_is_not_sent_without_the_right(
    engine: Counted, people: DirectoryPeople, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arbora.fleet.gateway_ops import _with_present_rights

    async def unchanged() -> str:
        return ""

    async def request() -> tuple[str, str]:
        caller = _caller(await _named(people, _claims()))
        _later(monkeypatch)
        check = _with_present_rights(caller, unchanged)
        before = await check()
        engine.scopes["usr:1"] = ("kg:read",)
        return before, await check()

    assert asyncio.run(request()) == ("", "the rights of the caller")


def test_a_locked_person_is_told_so_and_not_to_sign_in_again(
    engine: Counted, people: DirectoryPeople
) -> None:
    engine.status, engine.cut = "disabled", Cutoff(tokens=1_000)
    for claims, code in (
        (_claims(), "TOKEN_SUPERSEDED"),  # a token that was in use
        (_claims(iat=1_000, exp=2_004), "PERSON_REFUSED"),  # a new one
    ):
        with pytest.raises(PersonRefused) as refused:
            asyncio.run(_named(people, claims))
        assert refused.value.code == code


_S, _V = person_reading.RightsState, person_reading.RightsEvent


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [
        (_S.HELD, _V.CONFIRMED, _S.HELD),
        (_S.HELD, _V.UNANSWERED, _S.UNKNOWN),
        (_S.HELD, _V.LOST, _S.ENDED),
        (_S.UNKNOWN, _V.CONFIRMED, _S.HELD),
        (_S.UNKNOWN, _V.UNANSWERED, _S.UNKNOWN),
        (_S.UNKNOWN, _V.LOST, _S.ENDED),
    ],
)
def test_each_move_of_the_rights_of_a_request(
    state: Any, event: Any, target: Any
) -> None:
    assert person_reading.rights_transition(state, event) is target
    assert len(person_reading.RIGHTS_EDGES) == 6


@pytest.mark.parametrize("event", list(_V))
def test_an_ended_right_accepts_nothing(event: Any) -> None:
    with pytest.raises(person_reading.RightsWithdrawn) as refused:
        person_reading.rights_transition(_S.ENDED, event)
    assert (refused.value.from_state, refused.value.event) == (_S.ENDED, event)
    assert refused.value.code == "RIGHTS_WITHDRAWN"


class _Reads:
    """What the engine says of the person, one answer after the other."""

    def __init__(self, *answers: Any) -> None:
        self.left = list(answers)

    async def __call__(self) -> tuple[str, ...]:
        answer = self.left.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def _present(*answers: Any) -> tuple[Any, _Reads]:
    reads = _Reads(*answers)
    return person_reading.PresentRights(("kg:write",), reads), reads


def test_a_right_that_comes_back_does_not_revive_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _later(monkeypatch)
    present, reads = _present((), ("kg:write",))

    async def twice() -> None:
        for _ in range(2):
            with pytest.raises(person_reading.RightsWithdrawn):
                await present.require()

    asyncio.run(twice())
    assert present.state is _S.ENDED
    assert len(reads.left) == 1  # the end is final, so nobody asked again


@pytest.mark.parametrize(
    "fault", [OSError("no"), PersonRefused("IDENTITY_UNAVAILABLE")]
)
def test_a_request_goes_on_once_the_engine_answers_again(
    monkeypatch: pytest.MonkeyPatch, fault: Exception
) -> None:
    present, _reads = _present(fault, ("kg:write",))

    async def request() -> None:
        with monkeypatch.context() as patch:
            patch.setattr(person_reading, "RIGHT_AWAY_S", -1.0)
            with pytest.raises(person_reading.RightsWithdrawn):
                await present.require()
        assert present.state is _S.UNKNOWN
        await present.require()  # within the short time too: unknown is never enough

    asyncio.run(request())
    assert present.state is _S.HELD
