"""Who keeps a person out, and who may let them in again (ARBORA-IDENTITY-R062)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from itertools import product
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import identity, ops
from arbora.identity import disabling
from arbora.identity.disabling import (
    EDGES,
    DisablingAdmin,
    Side,
    Standing,
    StandingEvent,
    transition,
)
from arbora.identity.engine import ChangeUnrecorded, IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.ports import ending_tokens
from arbora.identity.token_cutoffs import TokenCutoffs
from tests.identity._scim_engine import Engine, marked
from tests.identity._two_calls import time_flies as time_flies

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


async def test_a_repeat_of_the_directory_is_not_taken_for_a_word_of_arbora() -> None:
    """The first message asks for the state only after the second has disabled."""
    engine = _engine()
    admin = marked(engine)
    slow = _Between(engine, "get", lambda: _does(admin, _E.DIRECTORY_DISABLES))
    await _does(DisablingAdmin(slow, engine.marks), _E.DIRECTORY_DISABLES)
    assert await admin.standing(ADA) is _S.BY_DIRECTORY
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status[ADA] == "active"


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
    time_flies: None, monkeypatch: pytest.MonkeyPatch, event: StandingEvent
) -> None:
    """Arbora's word is done all the same. The directory sends its call again."""
    engine = _engine()
    admin = marked(engine)

    async def away(*_args: Any) -> Any:
        raise IdentityUnavailable("away")

    with monkeypatch.context() as patch:
        patch.setattr(engine.marks, "get", away)
        with pytest.raises(IdentityUnavailable) as told:
            await _does(admin, event)
    by_arbora = event is _E.ARBORA_DISABLES
    assert engine.status.get(ADA) == ("disabled" if by_arbora else None)
    assert isinstance(told.value, ChangeUnrecorded) is by_arbora
    assert ("was set to disabled" in str(told.value)) is by_arbora
    await _does(admin, event)
    assert await admin.standing(ADA) is EDGES[_S.FREE, event]
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status[ADA] == ("disabled" if by_arbora else "active")


async def test_nobody_is_called_disabled_when_the_engine_did_not_do_it(
    time_flies: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    admin = marked(engine)

    async def away(*_args: Any, **_more: Any) -> Any:
        raise IdentityUnavailable("away")

    monkeypatch.setattr(engine.marks, "get", away)
    monkeypatch.setattr(admin, "_set", away)
    with pytest.raises(IdentityUnavailable, match="^away$"):
        await _does(admin, _E.ARBORA_DISABLES)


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


@pytest.mark.usefixtures("time_flies")
async def test_a_refused_second_try_leaves_no_mark_of_the_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The engine went away at the first try, and then refuses the last administrator."""
    engine = _engine()
    admin = marked(engine)
    refused = IdentityRefused("IDENTITY_PRECONDITION_FAILED")
    faults: list[Exception] = [IdentityUnavailable("away"), refused, refused]
    with monkeypatch.context() as patch:
        patch.setattr(engine, "set_status", lambda **_request: _raise(faults.pop(0)))
        with pytest.raises(IdentityRefused):
            await _does(admin, _E.ARBORA_DISABLES)
    assert not faults
    assert await admin.standing(ADA) is _S.FREE
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status.get(ADA, "active") == "active"


def _raise(fault: Exception) -> None:
    raise fault


@pytest.mark.parametrize("record", [b"{", b"[]", b'{"arbora": 1}', b'{"x": {"y": 1}}'])
async def test_a_damaged_record_keeps_the_person_out_until_both_enable(
    record: bytes,
) -> None:
    engine = _engine()
    admin = marked(engine)
    engine.marks.held[ADA] = (record, 3)
    assert await admin.standing(ADA) is _S.BY_BOTH
    await _does(admin, _E.DIRECTORY_DISABLES)
    ((_key, held),) = await engine.marks.scan("")
    assert set(json.loads(held)) == {"arbora", "directory", "under_way"}
    assert engine.status[ADA] == "disabled"
    await _does(admin, _E.DIRECTORY_ENABLES)
    assert engine.status[ADA] == "disabled"
    await _does(admin, _E.ARBORA_ENABLES)
    assert engine.status[ADA] == "active"


async def test_after_a_removal_for_good_the_answer_says_that_it_is_final() -> None:
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    await _sets(admin, "deprovisioned")
    told = await _does(admin, _E.DIRECTORY_ENABLES)
    assert "final" in told["note"] and told["status"] == "deprovisioned"
    context = SimpleNamespace(
        services={"identity_admin": admin},
        client=None,
        caller=SimpleNamespace(engine_claims={"principal": "usr:admin"}),
    )
    with pytest.raises(OperationRefused) as refused:
        await identity.handle_users_enable(context, {"user_id": ADA}, None)  # type: ignore[arg-type]
    assert refused.value.code == "USER_REMOVED"


async def test_the_audit_names_who_ended_the_word_of_a_directory() -> None:
    engine = _engine()
    events: list[tuple[str, str, Any]] = []

    async def audit(status: str, request: str, evidence: Any) -> None:
        events.append((status, request, evidence))

    admin = DisablingAdmin(engine, engine.marks, audit=audit)
    await _does(admin, _E.DIRECTORY_DISABLES)
    await _sets(admin, "active")
    assert events == []
    await _sets(admin, "active", directory_too=True)
    assert [event[0] for event in events] == ["reserved", "ok"]
    assert events[0][1] == events[1][1]
    assert events[0][2] == {"principal": ADA, "by": "usr:admin"}


async def test_an_unwritten_audit_event_ends_nobodys_word() -> None:
    engine = _engine()

    async def away(*_event: Any) -> None:
        raise IdentityUnavailable("away")

    admin = DisablingAdmin(engine, engine.marks, audit=away)
    await _does(admin, _E.DIRECTORY_DISABLES)
    with pytest.raises(IdentityUnavailable):
        await _sets(admin, "active", directory_too=True)
    assert await admin.standing(ADA) is _S.BY_DIRECTORY


async def test_whom_a_directory_could_not_take_out_is_named_until_it_is_done(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    engine = _engine()
    admin = marked(engine)

    async def away(*_args: Any) -> Any:
        raise IdentityUnavailable("away")

    with monkeypatch.context() as patch:
        patch.setattr(engine.marks, "put", away)
        with pytest.raises(IdentityUnavailable):
            await _does(admin, _E.DIRECTORY_DISABLES)
    assert admin.still_in == {ADA} and ADA in caplog.text
    context = SimpleNamespace(services={"identity_admin": admin})
    checks = ops._with_open_removals(context, {"engine": "ok"})
    assert ADA in checks["directory_removals"] and checks["engine"] == "ok"
    await _does(admin, _E.DIRECTORY_DISABLES)
    assert ops._with_open_removals(context, {"engine": "ok"}) == {"engine": "ok"}


@pytest.mark.parametrize("many", [2, 16, 32])
async def test_an_administrator_wins_against_many_calls_of_a_directory(
    many: int,
) -> None:
    """Being second at the record is no outage, so nothing is done past it."""
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    directory = [_does(admin, _E.DIRECTORY_ENABLES) for _ in range(many)]
    others = asyncio.gather(*directory, return_exceptions=True)
    told = await _does(admin, _E.ARBORA_DISABLES)
    assert told["status"] == engine.status[ADA] == "disabled", told
    assert await admin.standing(ADA) is _S.BY_ARBORA
    assert not [one for one in await others if isinstance(one, Exception)]


async def test_a_lost_answer_is_no_promise_that_somebody_is_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A directory enables, and stops just before it sets the account (F1)."""
    engine = _engine()
    admin = marked(engine)
    await _does(admin, _E.DIRECTORY_DISABLES)
    stopped, goes_on = asyncio.Event(), asyncio.Event()
    slow = marked(engine).for_directory()
    sets = slow._set

    async def held(*call: Any) -> Any:
        stopped.set()
        await goes_on.wait()
        return await sets(*call)

    monkeypatch.setattr(slow, "_set", held)
    enabling = asyncio.create_task(_sets(slow, "active"))
    await stopped.wait()
    monkeypatch.setattr(admin, "_records", _OneLost(engine.marks))
    putting_out = asyncio.create_task(_does(admin, _E.ARBORA_DISABLES))
    await asyncio.sleep(0.01)
    goes_on.set()
    told = await putting_out
    await asyncio.gather(enabling, return_exceptions=True)
    assert told["status"] == "disabled" == engine.status[ADA]
    assert await admin.standing(ADA) is _S.BY_ARBORA


class _OneLost:
    """The records, whose first answer does not come."""

    def __init__(self, records: Any) -> None:
        self._records, self._lost = records, False

    async def get(self, key: str) -> Any:
        if not self._lost:
            self._lost = True
            raise TimeoutError
        return await self._records.get(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._records, name)


async def test_without_the_whole_store_the_answer_names_what_is_uncertain(
    time_flies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The times of the tokens lie in the same store, so they can not be written either."""
    engine = _engine()

    async def away() -> Any:
        raise ConnectionError("away")

    port = ending_tokens(engine, TokenCutoffs(away, "g", lambda: {"principal": "p"}))
    with pytest.raises(ChangeUnrecorded, match="can undo it"):
        await _sets(port, "disabled")
    assert engine.status[ADA] == "disabled"


async def test_a_refusal_is_not_final_while_the_mark_may_stand(
    time_flies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mark is written, then the records stay away, and the engine refuses."""
    engine = _engine()
    admin = marked(engine)

    def last_administrator(**_request: Any) -> None:
        raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")

    monkeypatch.setattr(engine, "set_status", last_administrator)
    with monkeypatch.context() as patch:
        patch.setattr(admin, "_records", _AwayAfterTheMark(engine.marks))
        with pytest.raises(ChangeUnrecorded, match="refused.*put out later.*again"):
            await _does(admin, _E.ARBORA_DISABLES)
    assert await admin.standing(ADA) is _S.BY_ARBORA
    # The same call again finds the records, and takes the mark back.
    with pytest.raises(IdentityRefused):
        await _does(admin, _E.ARBORA_DISABLES)
    assert await admin.standing(ADA) is _S.FREE


class _AwayAfterTheMark:
    """The records, which nobody reaches any more once one of them was written."""

    def __init__(self, records: Any) -> None:
        self._records, self._written = records, False

    async def get(self, key: str) -> Any:
        if self._written:
            raise ConnectionError("away")
        return await self._records.get(key)

    async def put(self, *record: Any) -> Any:
        if self._written:
            raise ConnectionError("away")
        self._written = True
        return await self._records.put(*record)


async def test_others_do_not_hold_up_an_administrator_for_long(
    time_flies: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody else is always first at the record."""
    engine = _engine()
    admin = marked(engine)
    began = disabling._now_ms()

    async def always_second(*_record: Any) -> bool:
        await disabling.asyncio.sleep(0.6)
        return False

    monkeypatch.setattr(engine.marks, "put", always_second)
    with pytest.raises(ChangeUnrecorded, match="can undo it"):
        await _does(admin, _E.ARBORA_DISABLES)
    assert engine.status[ADA] == "disabled"
    assert disabling._now_ms() - began < 16_000


async def test_an_unknown_id_keeps_no_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine()
    admin = marked(engine)
    engine.accounts.clear()

    def nobody(**_request: Any) -> None:
        raise IdentityRefused("IDENTITY_NOT_FOUND")

    monkeypatch.setattr(engine, "set_status", nobody)
    with pytest.raises(IdentityRefused, match="IDENTITY_NOT_FOUND"):
        await _does(admin, _E.ARBORA_DISABLES)
    assert await admin.standing(ADA) is _S.FREE


class _Directory(Engine):
    def list(self, after: str | None = None, limit: int = 0) -> Any:
        names = sorted(who for who in self.accounts if who > (after or ""))
        return [{"principal_id": n} | self._status_of(n) for n in names[:limit]]


async def test_doctor_names_who_is_in_although_they_were_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _Directory(**{"s-ada": ADA, "s-bob": "usr:bob", "s-cid": "usr:cid"})
    monkeypatch.setattr(disabling, "_PAGE", 2)
    admin = marked(engine)
    context = SimpleNamespace(services={"identity_admin": admin})
    assert await ops._in_beside_a_mark(context) == {}
    for event in (_E.DIRECTORY_DISABLES, _E.ARBORA_DISABLES):
        await _does(admin, event)
    engine.status[ADA] = "active"  # a late request of the engine
    told = await ops._in_beside_a_mark(context)
    assert "1 active" in told["active_beside_a_mark"]
    assert told["active_beside_a_mark"].endswith(f"each once more: {ADA}")
    await _does(admin, _E.ARBORA_DISABLES)
    assert await ops._in_beside_a_mark(context) == {}
    monkeypatch.setattr(engine.marks, "scan", _away)
    assert "unknown" in (await ops._in_beside_a_mark(context))["active_beside_a_mark"]


async def _away(*_args: Any) -> Any:
    raise IdentityUnavailable("away")


def test_only_a_directory_speaks_as_one() -> None:
    assert marked(_engine())._side is Side.ARBORA
