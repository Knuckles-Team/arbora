"""ARBORA-FLEET-R041.17.4: a fleet goes into the engine in groups."""

from __future__ import annotations

import asyncio
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError

from arbora import semantic_content
from arbora.fleet import fleet_import
from arbora.fleet.fleet_import import Prepared, import_fleet
from arbora.fleet.onboarding_steps import ServerNotAnswering

FLEET = [
    SimpleNamespace(name=f"c-{n:03d}", url=f"http://c-{n}/mcp") for n in range(120)
]


def _stopped_at(refused: dict[str, str], names: Any, step: str) -> dict[str, Exception]:
    return {
        name: ValueError(f"{name}: {step}")
        for name in names
        if refused.get(name) == step
    }


class _Onboarding:
    """Records each engine operation of a pass, in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.refused: dict[str, str] = {}
        self.slow: dict[str, asyncio.Event] = {}
        #: Called when a connector is imported.
        self.on_import: Any = lambda _name: None
        self.unchanged: set[str] = set()
        #: Servers that do not answer at first, and when they answer after all.
        self.late: dict[str, asyncio.Event] = {}

    def _step(self, name: str, step: str) -> None:
        self.calls.append(step)
        if self.refused.get(name) == step:
            raise ValueError(f"{name}: {step}")

    async def answered(self, endpoint: Any) -> bool:
        if endpoint.name in self.slow:
            await self.slow[endpoint.name].wait()
        self._step(endpoint.name, "answered")
        return endpoint.name not in self.late

    async def answers_later(self, endpoint: Any) -> bool:
        await self.late[endpoint.name].wait()
        return True

    async def prepare(self, endpoint: Any, *, auth: Any) -> Prepared:
        self._step(endpoint.name, "prepare")
        return Prepared(endpoint, object())

    async def import_group(self, group: list[Prepared]) -> dict[str, Exception]:
        return await fleet_import.GroupImport(self, group).bring_in()

    async def store_group(self, group: list[Prepared]) -> dict[str, Exception]:
        return await fleet_import.GroupImport(self, group).store()

    async def published_components(self) -> dict[str, Any]:
        self.calls.append("published")
        return {}

    async def compare_head(self, item: Prepared) -> None:
        self._step(item.name, "head")
        item.changed = item.name not in self.unchanged

    async def ensure_authority(self) -> None:
        return None

    async def renew(self, endpoints: Any, *, refused: Any) -> None:
        self.calls.append("register")
        refused.update(_stopped_at(self.refused, endpoints, "register"))

    def decide_imports(self, _connectors: Any) -> object:
        self.calls.append("decide")
        return object()

    async def import_prepared(
        self, item: Prepared, _decisions: Any, _components: Any
    ) -> None:
        self.on_import(item.name)
        self._step(item.name, "import")

    async def keep_receipt(self, _item: Prepared) -> None:
        self.calls.append("receipt")

    async def keep_projection(self, _item: Prepared) -> None:
        return None

    async def take_over(self, item: Prepared) -> None:
        self.calls.append(f"take over {item.name}")

    async def describe(self, group: list[Prepared]) -> dict[str, Exception]:
        self.calls.append("describe")
        return _stopped_at(self.refused, [item.name for item in group], "describe")

    async def finish(self, item: Prepared) -> None:
        self.calls.append(f"finish {item.name}")


async def _run(onboarding: _Onboarding, fleet: Any = FLEET) -> dict[str, Any]:
    return {
        endpoint.name: (changed, fault)
        async for outcomes in import_fleet(onboarding, fleet, auth=None)
        for endpoint, changed, fault in outcomes
    }


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_a_group_reads_before_its_first_write_and_shares_its_writes() -> None:
    onboarding = _Onboarding()
    results = await _run(onboarding)
    assert len(results) == 120 and all(r == (True, None) for r in results.values())
    for shared in ("register", "decide", "published", "describe"):
        assert onboarding.calls.count(shared) == 1
    first_write = onboarding.calls.index("register")
    assert max(i for i, c in enumerate(onboarding.calls) if c == "head") < first_write
    # Nothing of a pack is taken over before its receipt is stored.
    stored = onboarding.calls.index("describe")
    assert all(not c.startswith("finish") for c in onboarding.calls[:stored])


@pytest.mark.parametrize(
    "step", ["answered", "prepare", "head", "register", "import", "describe"]
)
@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_a_faulty_connector_drops_out_alone(step: str) -> None:
    onboarding = _Onboarding()
    onboarding.refused = {"c-007": step}
    results = await _run(onboarding)
    assert [name for name, (_, fault) in results.items() if fault] == ["c-007"]
    assert "finish c-007" not in onboarding.calls
    assert sum(c.startswith("finish") for c in onboarding.calls) == 119


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_a_slow_connector_joins_a_later_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fleet_import, "GATHER_SECONDS", 0.01)
    onboarding = _Onboarding()
    # More servers than may be read at once do not answer, and hold up nobody.
    late = {e.name for e in FLEET[: fleet_import.READ_AT_ONCE + 1]}
    answer = asyncio.Event()
    onboarding.slow = dict.fromkeys(late, answer)
    done: list[str] = []
    async for outcomes in import_fleet(onboarding, FLEET, auth=None):
        done += [endpoint.name for endpoint, _, _ in outcomes]
        if len(done) == len(FLEET) - len(late):
            assert not late & set(done)
            answer.set()  # only now they answer
    assert set(done[-len(late) :]) == late and len(done) == len(FLEET)


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_groups_import_side_by_side_and_share_the_places() -> None:
    """An import that takes long holds one place and no other connector."""
    onboarding, hang = _Onboarding(), asyncio.Event()
    first, later = FLEET[0].name, FLEET[1].name
    onboarding.slow[later] = asyncio.Event()
    running: set[str] = set()
    most: list[int] = []
    begins = {first: onboarding.slow[later].set}
    waits = {first: hang.wait}
    beside: list[bool] = []

    def last() -> None:
        beside.append(first in running)
        hang.set()

    ends = {later: last}

    async def importing(item: Prepared, _decisions: Any, _components: Any) -> None:
        running.add(item.name)
        most.append(len(running))
        begins.get(item.name, lambda: None)()
        await waits.get(item.name, partial(asyncio.sleep, 0.01))()
        running.discard(item.name)
        ends.get(item.name, lambda: None)()

    onboarding.import_prepared = importing  # type: ignore[method-assign]
    results = await asyncio.wait_for(_run(onboarding, FLEET[:60]), 20)
    assert len(results) == 60 and set(results.values()) == {(True, None)}
    assert beside == [True], "the second group did not wait for the first"
    assert max(most) == fleet_import.IMPORTS_AT_ONCE


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_a_server_that_answers_late_joins_the_pass_that_still_runs() -> None:
    onboarding = _Onboarding()
    slow, late, silent = (FLEET[n].name for n in range(3))
    onboarding.slow[slow] = asyncio.Event()
    onboarding.late = {late: asyncio.Event(), silent: asyncio.Event()}
    seen: list[str] = []

    def imported(name: str) -> None:
        seen.append(name)
        if len(seen) == len(FLEET) - 3:  # the others waited for none of the three
            onboarding.late[late].set()
        if name == late:
            onboarding.slow[slow].set()

    onboarding.on_import = imported
    async with asyncio.timeout(20):
        results = await _run(onboarding)
    assert seen[-2:] == [late, slow]
    assert results[late] == (True, None)
    changed, fault = results[silent]
    assert not changed and isinstance(fault, ServerNotAnswering)
    assert all(r == (True, None) for n, r in results.items() if n != silent)


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_a_catalog_is_written_while_the_next_group_is_imported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fleet_import, "GATHER_SECONDS", 0.01)
    onboarding = _Onboarding()
    second, stored = asyncio.Event(), asyncio.Event()
    onboarding.slow = {"c-001": second}
    order: list[str] = []
    describe = onboarding.describe

    async def slow_answer(group: list[Prepared]) -> dict[str, Exception]:
        names = [item.name for item in group]
        if "c-000" in names:
            second.set()
            await stored.wait()  # the import of c-001 ends this wait
        order.append("+".join(names))
        return await describe(group)

    def imported(name: str) -> None:
        order.append(f"import {name}")
        if name == "c-001":
            stored.set()

    onboarding.describe = slow_answer  # type: ignore[method-assign]
    onboarding.on_import = imported
    results = await asyncio.wait_for(_run(onboarding, FLEET[:2]), 10)
    assert order == ["import c-000", "import c-001", "c-000", "c-001"]
    assert all(result == (True, None) for result in results.values())


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_the_catalog_is_read_once_nothing_more_can_be_imported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fleet_import, "GATHER_SECONDS", 0.01)
    monkeypatch.setattr(fleet_import, "QUIET_SECONDS", 0.2)
    onboarding = _Onboarding()
    second = asyncio.Event()
    onboarding.slow = {"c-001": second}
    # c-001 answers as soon as the first import is in.
    onboarding.on_import = lambda _name: second.set()
    shown: list[list[str]] = []

    def readable(group: list[Prepared]) -> None:
        shown.append([item.name for item in group])

    async for _ in import_fleet(onboarding, FLEET[:2], auth=None, readable=readable):
        pass
    assert shown == [["c-000", "c-001"]]


class _Passing:
    """Refuses one step of a connector a few times, as a busy engine does."""

    def __init__(self, onboarding: _Onboarding, code: str, times: int) -> None:
        self.onboarding, self.code, self.left = onboarding, code, times

    def __call__(self, name: str) -> None:
        self.onboarding.calls.append(f"send {name}")
        if name == "c-001" and self.left:
            self.left -= 1
            raise EngineResponseError(self.code)


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
@pytest.mark.parametrize(
    ("code", "times", "sent", "stopped"),
    [
        ("INTERNAL", 2, 3, False),
        ("UNAVAILABLE", 9, 3, True),
        ("PACK_HEAD_CONFLICT", 1, 1, True),
        ("ACCESS_DENIED", 1, 1, True),
    ],
)
async def test_only_a_passing_fault_is_tried_again_and_not_for_ever(
    code: str, times: int, sent: int, stopped: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(semantic_content, "REPEAT_PAUSES_S", (0.01, 0.01))
    onboarding = _Onboarding()
    onboarding.on_import = _Passing(onboarding, code, times)
    results = await _run(onboarding, FLEET[:3])
    assert onboarding.calls.count("send c-001") == sent
    assert onboarding.calls.count("send c-000") == 1  # the others are not sent again
    changed, fault = results["c-001"]
    assert (fault is not None, changed) == (stopped, not stopped)
    # Each try asks first what the engine holds now.
    assert onboarding.calls.count("head") == 3 + sent - 1


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
async def test_a_connector_that_is_tried_again_holds_up_no_other_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(fleet_import, "GATHER_SECONDS", 0.01)
    monkeypatch.setattr(semantic_content, "REPEAT_PAUSES_S", (0.4,))
    onboarding = _Onboarding()
    second = asyncio.Event()
    onboarding.slow = {"c-002": second}
    refuse = _Passing(onboarding, "WRITE_CONFLICT", 1)

    def on_import(name: str) -> None:
        second.set()  # c-002 is ready while c-001 waits for its next try
        refuse(name)

    onboarding.on_import = on_import
    assert all(r == (True, None) for r in (await _run(onboarding, FLEET[:3])).values())
    sent = [c for c in onboarding.calls if c.startswith("send ")]
    assert sent[-2:] == ["send c-002", "send c-001"]


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
async def test_a_pack_whose_answer_was_lost_counts_as_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(semantic_content, "REPEAT_PAUSES_S", (0.01,))
    onboarding = _Onboarding()

    def lose_the_answer(name: str) -> None:
        onboarding.calls.append(f"send {name}")
        onboarding.unchanged.add(name)  # the engine has it now
        raise ConnectionError("the answer is lost")

    onboarding.on_import = lose_the_answer
    assert await _run(onboarding, FLEET[:1]) == {"c-000": (True, None)}
    assert onboarding.calls.count("send c-000") == 1


@pytest.mark.spec("ARBORA-FLEET-R123")
async def test_a_pack_is_taken_over_before_it_is_read_and_without_its_catalog() -> None:
    """A refused catalog leaves no mapping of the pack before behind."""
    onboarding = _Onboarding()
    onboarding.refused = {"c-000": "describe"}
    onboarding.on_import = lambda name: onboarding.calls.append(f"import {name}")

    def readable(group: list[Prepared]) -> None:
        onboarding.calls.extend(f"readable {item.name}" for item in group)

    async for _ in import_fleet(onboarding, FLEET[:1], auth=None, readable=readable):
        pass
    order = [c for c in onboarding.calls if c.endswith("c-000") or c == "describe"]
    assert order[-4:-2] == ["import c-000", "take over c-000"]
    assert set(order[-2:]) == {"describe", "readable c-000"}


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
async def test_an_unreachable_engine_fails_the_group_and_finishes_nobody() -> None:
    onboarding: Any = _Onboarding()

    async def unreachable(_endpoints: Any, *, refused: Any) -> None:
        raise ConnectionError("engine")

    onboarding.renew = unreachable
    results = await _run(onboarding, FLEET[:3])
    assert all(isinstance(fault, ConnectionError) for _, fault in results.values())
    assert not [c for c in onboarding.calls if c.startswith("finish")]


LABEL = "http://www.w3.org/2000/01/rdf-schema#label"


def _losing(head: Any) -> _Onboarding:
    """An engine whose first answer is lost; ``head`` is what a read finds then."""
    onboarding = _Onboarding()
    heads: list[Any] = [(1, "old")]

    def lose(name: str) -> None:
        onboarding.calls.append(f"send {name}")
        heads.append(head)
        if len(heads) == 2:
            raise EngineResponseError("INTERNAL")

    async def read(item: Prepared) -> None:
        onboarding.calls.append("head")
        if isinstance(heads[-1], Exception):
            raise heads[-1]
        item.terms.head = heads[-1]
        item.changed = heads[-1] != (2, "ours")

    onboarding.on_import = lose
    onboarding.compare_head = read  # type: ignore[method-assign]
    return onboarding


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
@pytest.mark.parametrize(
    ("head", "sent", "fault"),
    [
        ((2, "ours"), 1, ""),  # it was written, only the answer was lost
        ((1, "old"), 2, ""),  # it was not written
        ((2, "other"), 1, "PACK_HEAD_CONFLICT"),
        (EngineResponseError("UNAVAILABLE"), 1, "UNAVAILABLE"),
    ],
)
async def test_after_a_lost_answer_the_head_says_whether_to_send_again(
    head: Any, sent: int, fault: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(semantic_content, "REPEAT_PAUSES_S", (0.01, 0.01))
    onboarding = _losing(head)
    changed, stopped = (await _run(onboarding, FLEET[1:2]))["c-001"]
    assert onboarding.calls.count("send c-001") == sent
    assert getattr(stopped, "code", "") == fault and changed is not bool(fault)
    # The second read decides; one that fails is not repeated.
    assert onboarding.calls.count("head") == 2


@pytest.mark.spec("ARBORA-FLEET-R041.17.9")
async def test_an_import_that_rests_on_an_approval_is_sent_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(semantic_content, "REPEAT_PAUSES_S", (0.01, 0.01))
    onboarding = _Onboarding()
    onboarding.on_import = _Passing(onboarding, "INTERNAL", 1)
    monkeypatch.setattr(
        onboarding,
        "decide_imports",
        lambda _names: SimpleNamespace(approved={"c-001"}),
    )
    results = await _run(onboarding, FLEET[:3])
    assert onboarding.calls.count("send c-001") == 1
    assert results["c-001"][1] is not None and results["c-002"][1] is None
