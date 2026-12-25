"""Who keeps a person out, and who may let them in again (ARBORA-IDENTITY-R062)."""

from __future__ import annotations

import asyncio
import json
from itertools import product
from typing import Any

import pytest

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
async def test_without_the_marks_the_person_goes_out_and_the_caller_learns_it(
    monkeypatch: pytest.MonkeyPatch, event: StandingEvent
) -> None:
    engine = _engine()
    admin = marked(engine)

    async def away(*_args: Any) -> Any:
        raise IdentityUnavailable("away")

    monkeypatch.setattr(engine.marks, "get", away)
    with pytest.raises(IdentityUnavailable):
        await _does(admin, event)
    assert engine.status[ADA] == "disabled"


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
