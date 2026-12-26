"""The bypass does not repeat a call that nobody knows the end of (R918.58)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_bypass_approvals import Mode, _session
from test_inner_calls import SCOPES

from arbora.api.domain.mcp_server import effect_journal
from arbora.api.domain.mcp_server.effect_journal import EgEffectJournal
from arbora.api.errors import FleetRefusal
from arbora.api.invoke import invoke
from arbora.api.invoke.attempts import (
    ATTEMPT_MS,
    by_another_attempt,
    lost_plan,
    used_in_time,
)
from arbora.api.invoke.audit import (
    CALL_OVER_MS,
    EffectReservation,
    ReservationState,
)
from arbora.api.invoke.open_calls import (
    Called,
    CallEvent,
    CallEventIllegal,
    Earlier,
    OpenCall,
    OpenCalls,
    asked_by,
    asked_fields,
    next_state,
)
from arbora.api.registry import Effect, Surface
from arbora.security.operation_result import OpError, OpResult
from tests.api._journal_items import PROCESS_CLAIMS, JournalItems
from tests.api._support import make_verified_caller

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.58")

RULE = {"approver_roles": ["editors"], "expires_after_ms": 600_000}


def _call(tool: str = "wipe", path: str = "/a") -> dict[str, Any]:
    return {"server": "shop", "tool": tool, "arguments": {"path": path}}


class Shop(Mode):
    """The bypass is on, and the journal is the real one over the engine's work items."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder, {})
        tools = ("wipe", "sweep")
        self.host.__init__(  # type: ignore[misc]
            {},
            dict.fromkeys(tools, Effect.DESTRUCTIVE),
            bypass_folder=folder,
            built_in=True,
        )
        self.as_session(_session())
        journal = EgEffectJournal(self.host.items.client, claims=lambda: PROCESS_CLAIMS)
        self.host.services = replace(self.host.services, effects=journal)
        self.on()

    def call(self, *asked: str, plan_ref: str = "") -> tuple[str, Any]:
        params = _call(*asked)
        ref = plan_ref or self.host.planned("fleet.call", params)
        return ref, self.host.confirm("fleet.call", params, ref)

    def lose(self, code: str = "INDETERMINATE") -> None:
        self.host.connector.failure = FleetRefusal(code, "shop", "wipe")
        assert self.call()[1].code == code
        self.host.connector.failure = None


@pytest.fixture
def shop(tmp_path: Path) -> Any:
    made = Shop(tmp_path / "bypass")
    yield made
    made.off()


@pytest.mark.parametrize("code", ["INDETERMINATE", "TIMEOUT", "CHILD_NOT_EXECUTED"])
def test_a_new_plan_after_a_lost_answer_waits_for_a_person(
    shop: Shop, code: str
) -> None:
    shop.lose(code)
    shop.host.restart()  # nothing of this is in the memory of the process
    # A plan of its own with other arguments: the agent could word the same act anew.
    ref, waits = shop.call("wipe", "/a/")
    assert (waits.code, shop.sent) == ("APPROVAL_REQUIRED", 1)
    assert "Look at the target first" in waits.details["next_step"]
    assert shop.call("sweep")[1].code == "OK"
    # The person looked, so this call runs and the next one asks nobody.
    shop.host.approve(ref, "operator")
    assert shop.call("wipe", "/a/", plan_ref=ref)[1].code == "OK"
    assert shop.call("wipe", "/b")[1].code == "OK"


def test_an_answer_that_is_there_asks_nobody(shop: Shop) -> None:
    shop.host.connector.failure = FleetRefusal("DENIED", "shop", "wipe")
    assert shop.call()[1].code == "DENIED"
    shop.host.connector.failure = None
    assert shop.call()[1].code == "OK"


def _reserved(shop: Shop, who: str = "person:ed", tool: str = "wipe") -> None:
    """A call that began and has written nothing since."""
    called = Called("tenant:one", who, f"fleet.call:shop:{tool}", "plan:other")
    asyncio.run(shop.host.services.effects.reserve(f"{who}{tool}", "binding", called))


def test_a_call_waits_while_another_one_of_the_tool_runs(shop: Shop) -> None:
    """The one before may do the same, also when it is worded in another way."""
    _reserved(shop)
    ref = ""
    for passed_ms in (0, 60_000, 240_000):
        shop.host.clock.now += passed_ms
        ref, waits = shop.call()
        assert (waits.code, shop.sent) == ("CAPACITY_THROTTLED", 0)
        assert waits.details["reason"] == "earlier_call_runs"
        assert "Try again later" in waits.details["next_step"]
    # Another tool does not wait, and nobody was asked meanwhile.
    assert shop.call("sweep")[1].code == "OK"
    assert shop.sent == 1
    # The same plan runs as soon as the call before it is over.
    row = next(iter(shop.host.items.rows.values()))
    row["metadata"]["call"] = "closed"
    assert shop.call(plan_ref=ref)[1].code == "OK"


def test_a_call_that_arbora_died_under_waits_for_a_person(shop: Shop) -> None:
    _reserved(shop)
    shop.host.clock.now += CALL_OVER_MS + 1
    assert shop.call()[1].code == "APPROVAL_REQUIRED"


def test_a_person_who_approves_does_not_close_a_call_that_still_runs(
    shop: Shop,
) -> None:
    _reserved(shop)
    ref, _waits = shop.call()
    shop.host.approve(ref, "operator")
    assert shop.call(plan_ref=ref)[1].code == "OK"
    assert shop.call()[1].code == "CAPACITY_THROTTLED"


def test_the_open_call_of_another_person_does_not_count(shop: Shop) -> None:
    _reserved(shop, "person:other")
    assert shop.call()[1].code == "OK"
    shop.host.clock.now += CALL_OVER_MS + 1
    assert shop.call()[1].code == "OK"


@pytest.mark.parametrize("tool", ["wipe and sweep", "a and b and c"])
def test_a_tool_may_have_the_word_and_in_its_name(shop: Shop, tool: str) -> None:
    shop.host.effects[tool] = Effect.DESTRUCTIVE
    _reserved(shop, tool=tool)
    assert shop.call(tool)[1].code == "CAPACITY_THROTTLED"


def test_a_connector_under_a_second_server_name_is_the_same_one() -> None:
    names = {"shop": "shop-connector", "shop-2": "shop-connector", "else": "other"}
    first, second, other, unknown = (
        asked_fields(Called("t", "p", f"fleet.call:{server}:wipe"), known)
        for server, known in (
            ("shop", names.__getitem__),
            ("shop-2", names.__getitem__),
            ("else", names.__getitem__),
            ("shop", lambda _server: ""),
        )
    )
    assert first["asked"] != second["asked"] and first["alike"] == second["alike"]
    assert other["alike"] != first["alike"] and unknown["alike"] == ""


async def test_the_open_call_under_another_server_name_is_found() -> None:
    items = JournalItems(lambda: 1_000)

    def connector_of(_server: str) -> str:
        return "shop-connector"

    journal = EgEffectJournal(
        items.client, claims=lambda: PROCESS_CLAIMS, connector_of=connector_of
    )
    await journal.reserve("k", "b", Called("t", "p", "fleet.call:shop:wipe", "plan:a"))
    calls = OpenCalls(items.client, lambda: PROCESS_CLAIMS, connector_of)
    grant = {"tenant": "t", "principal": "p", "gate_subject": "fleet.call:shop-2:wipe"}
    plan = {"lease_id": "plan:b", "grant": grant}
    assert await calls.earlier(plan, 1_000) is Earlier.RUNNING
    assert await calls.earlier({**plan, "lease_id": "plan:a"}, 1_000) is Earlier.NONE


def test_a_journal_that_can_not_be_read_leaves_the_call_to_a_person(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fails(**_asked: Any) -> Any:
        raise ConnectionError("no engine")

    monkeypatch.setattr(shop.host.items, "list", fails)
    assert shop.call()[1].code == "APPROVAL_REQUIRED"


LEGAL = {
    ("running", "answer"): "closed",
    ("running", "lose"): "to_check",
    ("running", "look"): "closed",
    ("to_check", "look"): "closed",
    ("running", "release"): "not_begun",
    ("not_begun", "take_up"): "running",
    ("running", "take_over"): "running",
}


@pytest.mark.parametrize("state", OpenCall)
@pytest.mark.parametrize("event", CallEvent)
def test_an_entry_moves_only_along_its_edges(state: OpenCall, event: CallEvent) -> None:
    wanted = LEGAL.get((state.value, event.value))
    if wanted is not None:
        assert next_state(state, event) == wanted
        return
    with pytest.raises(CallEventIllegal) as refused:
        next_state(state, event)
    assert (refused.value.state, refused.value.event) == (state, event)


def test_only_a_connector_call_is_named() -> None:
    assert asked_by("tenant:one", "person:ed", "memory.write") == ""
    assert (
        len(
            {
                asked_by(tenant, who, "fleet.call:s:t")
                for tenant, who in ("ab", "bb", "ba")
            }
        )
        == 3
    )


class _Faulty:
    """The store of the plans; some of its next answers do not arrive."""

    def __init__(self, leases: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self._leases, self._patch = leases, monkeypatch
        self._real = {"get": leases.get, "transition": leases.transition}

    def fail(self, name: str, *, times: int, applied: bool = False) -> None:
        left = [times]

        async def answer(**asked: Any) -> Any:
            wanted = name == "get" or asked["to"] == "consumed"
            if not (wanted and left[0]):
                return await self._real[name](**asked)
            left[0] -= 1
            if applied:
                await self._real[name](**asked)
            raise ConnectionError("no answer")

        self._patch.setattr(self._leases, name, answer)


@pytest.mark.spec("ARBORA-OPS-R009.17")
def test_a_fault_of_the_plan_store_costs_no_approval(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _Faulty(shop.host.leases, monkeypatch)
    ref = shop.host.planned("fleet.call", _call())
    store.fail("transition", times=2)
    for _ in range(2):
        assert shop.call(plan_ref=ref)[1].code == "UNAVAILABLE"
    assert shop.host.connector.sent == []
    # Nothing was sent, so nobody has to look at it before the next call.
    ended = [row["metadata"]["call"] for row in shop.host.items.rows.values()]
    assert ended == ["not_begun"]
    for _ in range(3):
        assert shop.call(plan_ref=ref)[1].code == "OK"
    assert len(shop.host.connector.sent) == 1


@pytest.mark.spec("ARBORA-OPS-R009.17")
def test_a_plan_that_was_used_without_an_answer_is_not_sent_again(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _Faulty(shop.host.leases, monkeypatch)
    ref = shop.host.planned("fleet.call", _call())
    store.fail("transition", times=1, applied=True)
    assert shop.call(plan_ref=ref)[1].code == "INDETERMINATE"
    for _ in range(2):
        # The bypass is on, and still a person has to look first.
        assert shop.call(plan_ref=ref)[1].code == "APPROVAL_REQUIRED"
    assert shop.host.connector.sent == []


@pytest.mark.spec("ARBORA-OPS-R009.17")
async def test_of_two_attempts_one_takes_the_entry_up() -> None:
    items = JournalItems(lambda: 1)
    journal = EgEffectJournal(items.client, claims=lambda: PROCESS_CLAIMS)
    called = Called("tenant:one", "person:ed", "fleet.call:shop:wipe", "p")
    first = await journal.reserve("k", "b", called)
    await journal.release(first.reference)
    assert (await journal.reserve("k", "another")).state == "conflict"
    both = await asyncio.gather(*(journal.reserve("k", "b", called) for _ in "ab"))
    assert sorted(one.state for one in both) == ["acquired", "pending"]
    # The holder from before can neither end nor release what another one holds now.
    with pytest.raises(RuntimeError):
        await journal.release(first.reference)


def _another_process(shop: Shop) -> None:
    """Arbora started again: nothing of the earlier attempts is in its memory."""
    items = shop.host.items.client
    journal = EgEffectJournal(items, claims=lambda: PROCESS_CLAIMS)
    shop.host.services = replace(shop.host.services, effects=journal)


def _stopped_at_the_plan(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, *, used: bool
) -> str:
    """An approved call that was stopped while arbora used its plan."""
    real = shop.host.leases.transition

    async def stopped(**asked: Any) -> Any:
        if asked["to"] != "consumed":
            return await real(**asked)
        monkeypatch.setattr(shop.host.leases, "transition", real)
        if used:
            await real(**asked)
        raise asyncio.CancelledError

    ref: str = shop.host.planned("fleet.call", _call())
    monkeypatch.setattr(shop.host.leases, "transition", stopped)
    with pytest.raises(asyncio.CancelledError):
        shop.call(plan_ref=ref)
    assert shop.host.connector.sent == []
    return ref


@pytest.mark.spec("ARBORA-OPS-R009.17")
def test_a_stop_while_the_plan_is_used_costs_no_approval(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = _stopped_at_the_plan(shop, monkeypatch, used=False)
    assert [shop.call(plan_ref=ref)[1].code for _ in range(3)] == ["OK"] * 3
    assert len(shop.host.connector.sent) == 1


@pytest.mark.spec("ARBORA-OPS-R009.17")
def test_a_stop_after_the_plan_was_used_sends_nothing(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = _stopped_at_the_plan(shop, monkeypatch, used=True)
    codes = {shop.call(plan_ref=ref)[1].code for _ in range(3)}
    assert "OK" not in codes and shop.host.connector.sent == []


@pytest.mark.spec("ARBORA-OPS-R009.17")
def test_after_a_crash_the_approved_call_can_still_go_out(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = _stopped_at_the_plan(shop, monkeypatch, used=False)
    _another_process(shop)
    (row,) = shop.host.items.rows.values()
    row["updated_at_ms"] = int(time.time() * 1000)
    # The other process could still be alive, and its attempt too.
    assert shop.call(plan_ref=ref)[1].code != "OK"
    assert shop.host.connector.sent == []
    row["updated_at_ms"] -= 61_000
    assert [shop.call(plan_ref=ref)[1].code for _ in range(2)] == ["OK"] * 2
    assert len(shop.host.connector.sent) == 1


async def _attempts(
    *attempts: Awaitable[Any],
) -> tuple[list[asyncio.Task[None]], list[Any]]:
    """Attempts at once, whose tasks go on after the answers of the journal."""
    answers: asyncio.Queue[Any] = asyncio.Queue()

    async def stay(asked: Awaitable[Any]) -> None:
        await answers.put(await asked)
        await asyncio.Event().wait()

    tasks = [asyncio.create_task(stay(asked)) for asked in attempts]
    return tasks, [await answers.get() for _ in tasks]


@pytest.mark.spec("ARBORA-OPS-R009.17")
async def test_one_of_many_takes_over_and_never_from_a_living_attempt() -> None:
    items = JournalItems(lambda: 1)
    journal = EgEffectJournal(items.client, claims=lambda: PROCESS_CLAIMS)
    called = Called("tenant:one", "person:ed", "fleet.call:shop:wipe", "p")
    [living], [first] = await _attempts(journal.reserve("k", "b", called))
    assert (await journal.take_over("k", "b")).state == "pending"
    living.cancel()
    await asyncio.wait([living])
    assert (await journal.take_over("k", "another")).state == "conflict"
    takers, many = await _attempts(
        journal.take_over("k", "b"),
        journal.take_over("k", "b"),
        journal.take_over("k", "b"),
    )
    assert len(takers) == 3
    assert sorted(one.state for one in many) == ["acquired", "pending", "pending"]
    (taken,) = [one for one in many if one.state == "acquired"]
    assert taken.again
    # The attempt from before writes nothing over the one that has the entry now.
    with pytest.raises(RuntimeError):
        await journal.complete(first.reference, OpError("PLAN_CONSUMED"))
    await journal.complete(taken.reference, OpResult("done"))
    assert (await journal.take_over("k", "b")).state == "completed"


@pytest.mark.spec("ARBORA-OPS-R009.17")
async def test_an_entry_that_another_process_took_up_is_left_to_it() -> None:
    items = JournalItems(lambda: int(time.time() * 1000))
    here, there = (
        EgEffectJournal(items.client, claims=lambda: PROCESS_CLAIMS) for _ in "ab"
    )
    called = Called("tenant:one", "person:ed", "fleet.call:shop:wipe", "p")
    first = await here.reserve("k", "b", called)
    await here.release(first.reference)
    assert (await there.reserve("k", "b", called)).state == "acquired"
    # The first process holds the lease by name, and still the entry is not its own.
    assert (await here.take_over("k", "b")).state == "pending"


def _asked(shop: Shop, services: Any, ref: str) -> Any:
    """The confirmation of the person, as one request of its own."""
    asks = make_verified_caller("example:write")(
        **{"effective_scopes": SCOPES, **shop.host.asker}
    )
    options = {"services": services, "require_plan": True, "plan_ref": ref}
    return invoke("fleet.call", _call(), asks, Surface.HTTP, **options)


def _held_before_the_use(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Each use of a plan waits until ``go``, after the plan was read as unused."""
    real = shop.host.leases.transition
    held = SimpleNamespace(count=0, go=asyncio.Event())

    async def transition(**asked: Any) -> Any:
        if asked["to"] == "consumed":
            held.count += 1
            await held.go.wait()
        return await real(**asked)

    monkeypatch.setattr(shop.host.leases, "transition", transition)
    return held


async def _until(ready: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not ready():
            await asyncio.sleep(0)


@pytest.mark.spec("ARBORA-OPS-R009.18")
def test_two_processes_that_read_the_plan_as_unused_send_once(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first attempt stalled for over a minute, and another process took it over."""
    ref = shop.host.planned("fleet.call", _call())

    async def both() -> list[Any]:
        held = _held_before_the_use(shop, monkeypatch)
        first = asyncio.create_task(_asked(shop, shop.host.services, ref))
        await _until(lambda: held.count == 1)
        for row in shop.host.items.rows.values():
            row["updated_at_ms"] = int(time.time() * 1000) - ATTEMPT_MS - 1_000
        _another_process(shop)
        second = asyncio.create_task(_asked(shop, shop.host.services, ref))
        await _until(lambda: held.count == 2)
        held.go.set()
        return list(await asyncio.gather(first, second))

    codes = [found.code for found in asyncio.run(both())]
    assert len(shop.host.connector.sent) == 1
    assert "INDETERMINATE" in codes


@pytest.mark.spec("ARBORA-OPS-R009.18")
def test_a_second_request_while_the_first_one_claims_sends_nothing(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = shop.host.planned("fleet.call", _call())
    real = shop.host.items.claim

    async def both() -> list[Any]:
        claiming, go = asyncio.Event(), asyncio.Event()

        async def slow(request: Any) -> Any:
            claiming.set()
            await go.wait()
            return await real(request)

        monkeypatch.setattr(shop.host.items, "claim", slow)
        first = asyncio.create_task(_asked(shop, shop.host.services, ref))
        await claiming.wait()
        monkeypatch.setattr(shop.host.items, "claim", real)
        second = await _asked(shop, shop.host.services, ref)
        go.set()
        return [await first, second]

    first, second = asyncio.run(both())
    assert (first.code, second.code == "OK") == ("OK", False)
    assert len(shop.host.connector.sent) == 1


@pytest.mark.spec("ARBORA-OPS-R009.18")
def test_an_attempt_past_its_time_can_not_use_the_plan(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = shop.host.planned("fleet.call", _call())
    monkeypatch.setattr(effect_journal, "USE_S", 0.2)

    async def stalled() -> Any:
        _held_before_the_use(shop, monkeypatch)
        return await _asked(shop, shop.host.services, ref)

    late = asyncio.run(stalled())
    assert (late.code, late.details["reason"]) == (
        "UNAVAILABLE",
        "the plan was not used in time",
    )
    assert shop.host.status(ref) == "active" and shop.host.connector.sent == []


@pytest.mark.spec("ARBORA-OPS-R009.18")
async def test_an_answer_after_the_time_of_the_attempt_sends_nothing() -> None:
    """The loop was held up: the use came through, and its time was over."""

    async def used() -> None:
        time.sleep(0.05)

    use_by = asyncio.get_running_loop().time() + 0.01
    held = EffectReservation("r", ReservationState.ACQUIRED, use_by=use_by)
    assert (await used_in_time(used(), held)).code == "INDETERMINATE"


@pytest.mark.parametrize(
    ("lease", "code"),
    [
        ({"status": "active"}, "PLAN_EXPIRED"),
        ({"status": "expired"}, "PLAN_EXPIRED"),
        ({"status": "consumed"}, "INDETERMINATE"),
        (None, "INDETERMINATE"),
    ],
)
@pytest.mark.spec("ARBORA-OPS-R009.18")
def test_a_lost_comparison_says_that_another_attempt_may_have_sent(
    lease: Any, code: str
) -> None:
    held = EffectReservation("r", ReservationState.ACQUIRED)
    assert by_another_attempt(lost_plan(lease), held).code == code
