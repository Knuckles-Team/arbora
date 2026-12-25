"""Who keeps a person out, and who may let them in again (ARBORA-IDENTITY-R062)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from itertools import product
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import identity
from arbora.identity.disabling import (
    EDGES,
    DisablingAdmin,
    Side,
    Standing,
    StandingEvent,
    transition,
)
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from tests.identity._scim_engine import Engine, marked

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R062")
_S, _E, ADA = Standing, StandingEvent, "usr:ada"
_WAY = {
    _S.FREE: (),
    _S.BY_ARBORA: (_E.ARBORA_DISABLES,),
    _S.BY_DIRECTORY: (_E.DIRECTORY_DISABLES,),
    _S.BY_BOTH: (_E.DIRECTORY_DISABLES, _E.ARBORA_DISABLES),
}


def _engine() -> Engine:
    return Engine(**{"s-ada": ADA})


async def _does(admin: DisablingAdmin, event: StandingEvent, who: str = "w") -> Any:
    port = admin.for_directory() if event.startswith("directory") else admin
    status = "active" if event.endswith("enables") else "disabled"
    request = {"principal_id": ADA, "status": status}
    claims = {"principal": who}
    return await port.identity(
        None, claims, "user", "set_status", request, expect="done"
    )


def test_every_event_has_an_answer_in_every_state() -> None:
    assert set(EDGES) == set(product(Standing, StandingEvent))


@pytest.mark.parametrize(("state", "event"), EDGES)
async def test_the_account_follows_each_transition(
    state: Standing, event: StandingEvent
) -> None:
    engine = _engine()
    admin = marked(engine)
    for before in _WAY[state]:
        await _does(admin, before)
    assert await admin.standing(ADA) is state
    for _ in range(2):  # A repeat changes nothing more.
        await _does(admin, event)
        assert await admin.standing(ADA) is transition(state, event)
        free = transition(state, event) is _S.FREE
        assert engine.status.get(ADA, "active") == ("active" if free else "disabled")


@pytest.mark.parametrize("last", [_E.ARBORA_ENABLES, _E.DIRECTORY_ENABLES])
async def test_only_both_words_together_let_the_person_in(last: StandingEvent) -> None:
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    await _does(admin, _E.ARBORA_DISABLES)
    (first,) = {_E.ARBORA_ENABLES, _E.DIRECTORY_ENABLES} - {last}
    told = await _does(admin, first)
    assert engine.status[ADA] == "disabled"
    if first is _E.ARBORA_ENABLES:
        assert told["status"] == "disabled" and "directory" in told["note"]
    await _does(admin, last)
    assert engine.status[ADA] == "active"


async def test_a_mark_says_who_and_when_and_the_first_one_stays() -> None:
    engine = _engine()
    admin = marked(engine)
    for who in ("usr:admin", "usr:other"):
        await _does(admin, _E.ARBORA_DISABLES, who)
    ((_key, held),) = await engine.marks.scan("")
    marks = json.loads(held)
    assert marks["directory"] is None
    assert marks["arbora"]["who"] == "usr:admin"
    assert marks["arbora"]["at_ms"] > 0 and marks["arbora"]["why"] == "disabled"


async def test_a_removal_for_good_outlasts_a_disabling_of_the_directory() -> None:
    engine = _engine()
    admin = marked(engine)
    gone = {"principal_id": ADA, "status": "deprovisioned"}
    await admin.identity(None, {}, "user", "set_status", gone, expect="done")
    for event in (_E.DIRECTORY_DISABLES, _E.DIRECTORY_ENABLES):
        await _does(admin, event)
        assert engine.status[ADA] == "deprovisioned"


async def _sets(admin: Any, status: str, **more: bool) -> Any:
    request = {"principal_id": ADA, "status": status, **more}
    claims = {"principal": "usr:admin"}
    return await admin.identity(
        None, claims, "user", "set_status", request, expect="done"
    )


@pytest.mark.parametrize("before", _WAY.values())
@pytest.mark.parametrize("kind", ["users", "service_accounts"])
async def test_a_removal_for_good_after_a_disabling_is_done(
    before: tuple[StandingEvent, ...], kind: str
) -> None:
    """Whoever disabled the account before; the directory sync speaks as arbora."""
    engine = _engine()
    admin = marked(engine)
    for event in before:
        await _does(admin, event, "usr:first")
    caller = SimpleNamespace(engine_claims={"principal": "usr:admin"}, principal="p")
    services = {"identity_admin": admin}
    context = SimpleNamespace(services=services, client=None, caller=caller)
    params = {"user_id": ADA, "service_account_id": ADA}
    op = getattr(identity, f"handle_{kind}_deprovision")
    assert (await op(context, params, None))["value"] == {"deprovisioned": True}
    assert engine.status[ADA] == "deprovisioned"
    who = "usr:first" if _E.ARBORA_DISABLES in before else "usr:admin"
    ((_key, held),) = await engine.marks.scan("")
    assert json.loads(held)["arbora"]["who"] == who
    with pytest.raises(IdentityRefused):
        for event in (_E.DIRECTORY_ENABLES, _E.ARBORA_ENABLES):
            await _does(admin, event)
    assert engine.status[ADA] == "deprovisioned"


async def test_a_refused_removal_leaves_the_earlier_mark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.ARBORA_DISABLES)
    before = await engine.marks.scan("")

    def refuses(**_request: Any) -> None:
        raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")

    monkeypatch.setattr(engine, "set_status", refuses)
    with pytest.raises(IdentityRefused):
        await _sets(admin, "deprovisioned")
    assert await engine.marks.scan("") == before


@pytest.mark.parametrize(
    ("found", "kept", "after"),
    [
        ("active", "disabled", "active"),
        ("disabled", "disabled", "disabled"),
        ("pending_reset", "disabled", "disabled"),
        ("pending_verification", "disabled", "disabled"),
        ("deprovisioned", "deprovisioned", "deprovisioned"),
    ],
)
async def test_a_directory_disables_an_account_in_every_state(
    found: str, kept: str, after: str
) -> None:
    """A state that nobody marked is no work of the directory, so it can not end it."""
    engine = _engine()
    engine.status[ADA] = found
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    assert engine.status[ADA] == kept
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status[ADA] == after


async def test_an_administrator_ends_the_word_of_a_directory_that_is_gone() -> None:
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    assert "directory_too" in (await _sets(admin, "active"))["note"]
    assert engine.status[ADA] == "disabled"
    await _sets(admin.for_directory(), "disabled", directory_too=True)
    await _sets(admin, "active", directory_too=True)
    assert engine.status[ADA] == "active"
    assert await admin.standing(ADA) is _S.FREE


async def test_a_directory_can_not_end_what_arbora_said() -> None:
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    await _does(admin, _E.ARBORA_DISABLES)
    told = await _sets(admin.for_directory(), "active", directory_too=True)
    assert "administrator" in told["note"] and "directory" not in told["note"]
    assert await admin.standing(ADA) is _S.BY_ARBORA


class _Between:
    """A port that lets something else happen once, just before one of its calls."""

    def __init__(self, engine: Engine, op: str, then: Callable[[], Any]) -> None:
        self._engine, self._op, self._then = engine, op, [then]

    async def identity(self, *call: Any, **more: Any) -> Any:
        if call[3] == self._op and self._then:
            await self._then.pop()()
        return await self._engine.identity(*call, **more)


async def test_an_account_follows_the_marks_that_changed_before_it_was_set() -> None:
    """An administrator disables; another one enables before the first call is through."""
    engine = _engine()
    admin = marked(engine)
    slow = _Between(engine, "set_status", lambda: _does(admin, _E.ARBORA_ENABLES))
    await _does(DisablingAdmin(slow, engine.marks), _E.ARBORA_DISABLES)
    assert await admin.standing(ADA) is _S.FREE
    assert engine.status[ADA] == "active"


async def test_a_repeat_of_the_directory_is_not_taken_for_a_word_of_arbora() -> None:
    """The first message asks for the state only after the second has disabled."""
    engine = _engine()
    admin = marked(engine)
    slow = _Between(engine, "get", lambda: _does(admin, _E.DIRECTORY_DISABLES))
    await _does(DisablingAdmin(slow, engine.marks), _E.DIRECTORY_DISABLES)
    assert await admin.standing(ADA) is _S.BY_DIRECTORY
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status[ADA] == "active"


class _Dying:
    """Marks and accounts of which call number ``dies`` and all after it fail.

    Just before call number ``at`` arbora disables the person, from its first to last step.
    """

    def __init__(self, engine: Engine, dies: int, at: int) -> None:
        self._engine, self._dies, self._at, self._calls = engine, dies, at, 0

    async def _one(self) -> None:
        self._calls += 1
        if self._calls == self._at:
            await _does(marked(self._engine), _E.ARBORA_DISABLES)
        if self._calls >= self._dies:
            raise IdentityUnavailable("away")

    async def identity(self, *call: Any, **more: Any) -> Any:
        await self._one()
        return await self._engine.identity(*call, **more)

    async def get(self, key: str) -> Any:
        await self._one()
        return await self._engine.marks.get(key)

    async def put(self, *what: Any) -> Any:
        await self._one()
        return await self._engine.marks.put(*what)


@pytest.mark.parametrize(
    ("at", "dies"),
    [(at, dies) for dies in range(1, 7) for at in range(1, min(dies, 5) + 1)],
)
async def test_the_repeat_of_the_directory_finishes_what_stopped(
    at: int, dies: int
) -> None:
    """The engine goes away in the middle, and arbora disabled the person before that."""
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    port = _Dying(engine, dies, at)
    with contextlib.suppress(IdentityUnavailable):
        await _does(DisablingAdmin(port, port), _E.DIRECTORY_ENABLES)
    if await admin.standing(ADA) is _S.FREE:
        pytest.fail("the call was through before arbora disabled the person")
    for _ in range(2):
        await _does(admin, _E.DIRECTORY_ENABLES)
        assert engine.status[ADA] == "disabled"
        assert await admin.standing(ADA) is _S.BY_ARBORA


async def test_a_refused_disabling_leaves_no_mark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    admin = marked(engine)

    def last_administrator(**_request: Any) -> None:
        raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")

    monkeypatch.setattr(engine, "set_status", last_administrator)
    with pytest.raises(IdentityRefused):
        await _does(admin, _E.DIRECTORY_DISABLES)
    assert await admin.standing(ADA) is _S.FREE


@pytest.mark.parametrize("event", [_E.ARBORA_DISABLES, _E.DIRECTORY_DISABLES])
async def test_without_the_marks_the_caller_learns_that_nothing_is_finished(
    monkeypatch: pytest.MonkeyPatch, event: StandingEvent
) -> None:
    """Arbora's word is done all the same. The directory sends its call again."""
    engine = _engine()
    admin = marked(engine)

    async def away(*_args: Any) -> Any:
        raise IdentityUnavailable("away")

    with monkeypatch.context() as patch:
        patch.setattr(engine.marks, "get", away)
        with pytest.raises(IdentityUnavailable):
            await _does(admin, event)
    by_arbora = event is _E.ARBORA_DISABLES
    assert engine.status.get(ADA) == ("disabled" if by_arbora else None)
    await _does(admin, event)
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status[ADA] == ("disabled" if by_arbora else "active")


@pytest.mark.parametrize(
    ("before", "events", "status"),
    [
        ((), (_E.ARBORA_DISABLES, _E.DIRECTORY_ENABLES), "disabled"),
        (
            (_E.DIRECTORY_DISABLES,),
            (_E.ARBORA_DISABLES, _E.DIRECTORY_ENABLES),
            "disabled",
        ),
        (
            (_E.ARBORA_DISABLES,),
            (_E.DIRECTORY_DISABLES, _E.ARBORA_ENABLES),
            "disabled",
        ),
        (
            (_E.DIRECTORY_DISABLES, _E.ARBORA_DISABLES),
            (_E.DIRECTORY_ENABLES, _E.ARBORA_ENABLES),
            "active",
        ),
    ],
)
@pytest.mark.parametrize("late", range(12))
@pytest.mark.parametrize("turned", [True, False])
async def test_of_two_words_at_once_both_count(
    before: tuple[StandingEvent, ...],
    events: tuple[StandingEvent, StandingEvent],
    status: str,
    late: int,
    turned: bool,
) -> None:
    engine = _engine()
    admin = marked(engine)
    for event in before:
        await _does(admin, event)
    first, second = reversed(events) if turned else events

    async def later() -> None:
        for _ in range(late):
            await asyncio.sleep(0)
        await _does(admin, second)

    await asyncio.gather(_does(admin, first), later())
    assert engine.status[ADA] == status


def test_only_a_directory_speaks_as_one() -> None:
    assert marked(_engine())._side is Side.ARBORA
