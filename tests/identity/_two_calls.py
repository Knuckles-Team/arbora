"""Runs overlapping calls of :class:`DisablingAdmin` in one given order, step by step.

A step is one request to the engine. The calls are driven by hand, without an event loop,
so an order is a list of names and each order can be run again.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Generator, Iterator, Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.identity import disabling
from arbora.identity.disabling import _OVER_MS, DisablingAdmin, Marks, Side
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from tests.identity._scim_engine import _EDGES

ADA = "usr:ada"
#: What a caller can say: its side, the state, and whether it ends the directory's word.
WORDS: dict[str, tuple[Side, str, bool]] = {
    "arbora off": (Side.ARBORA, "disabled", False),
    "arbora on": (Side.ARBORA, "active", False),
    "both on": (Side.ARBORA, "active", True),
    "arbora gone": (Side.ARBORA, "deprovisioned", False),
    "directory off": (Side.DIRECTORY, "disabled", False),
    "directory on": (Side.DIRECTORY, "active", False),
}


class Step:
    """One request that waits until the order lets it go on."""

    def __init__(self, waits: bool = False, sets: bool = False) -> None:
        self.waits, self.sets = waits, sets

    def __await__(self) -> Generator[Step]:
        yield self


class World:
    """The account and its record, and the requests that come late."""

    def __init__(self) -> None:
        self.status, self.record, self.version = "active", None, 0
        self.now_ms = 1_000_000
        #: The engine lets nobody put this person out: they are the last administrator.
        self.is_needed = False
        self.late: list[Callable[[], Any]] = []

    @property
    def marks(self) -> Marks:
        return disabling._read(self.record)

    def set_status(self, status: str) -> None:
        needed = self.is_needed and self.status == "active" != status
        if needed or status != self.status and status not in _EDGES[self.status]:
            raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")
        self.status = status

    def put(self, version: int, new: bytes) -> bool:
        if version != self.version:
            return False
        self.record, self.version = new, version + 1  # type: ignore[assignment]
        return True

    @property
    def is_true(self) -> bool:
        """Whether the account is what the marks say."""
        return self.status == self.marks.status


class Caller:
    """The engine for one call. From request ``dies`` on, no answer comes any more.

    ``how`` says what became of that request: it never came, it was done, or it is done
    later. With ``once`` only that one answer is missing.
    """

    def __init__(
        self, world: World, dies: int = 0, how: str = "never", once: bool = False
    ) -> None:
        self._world, self._dies, self._how, self.asked = world, dies, how, 0
        self._once = once

    async def _asks(self, does: Callable[[], Any], sets: bool = False) -> Any:
        await Step(sets=sets)
        self.asked += 1
        if self._answers:
            return does()
        if self.asked == self._dies and self._how == "done":
            does()
        if self.asked == self._dies and self._how == "later":
            self._world.late.append(does)
        raise IdentityUnavailable("away")

    @property
    def _answers(self) -> bool:
        over = self._once and self.asked > self._dies
        return over or not self._dies or self.asked < self._dies

    async def identity(self, *call: Any, expect: str) -> Any:
        _client, _claims, _family, op, request = call
        if op == "get":
            return await self._asks(lambda: {"status": self._world.status})
        status = request["status"]
        return await self._asks(lambda: self._world.set_status(status), sets=True)

    async def get(self, _key: str) -> Any:
        return await self._asks(lambda: (self._world.record, self._world.version))

    async def put(self, _key: str, version: int, new: bytes) -> Any:
        return await self._asks(lambda: self._world.put(version, new))


class Running:
    """One call on its way to an answer."""

    def __init__(self, world: World, word: str, caller: Caller | None = None) -> None:
        side, status, too = WORDS[word]
        self.world, self.word = world, word
        self.caller = caller or Caller(world)
        port = DisablingAdmin(self.caller, self.caller, side)
        request = {"principal_id": ADA, "status": status, "directory_too": too}
        claims = {"principal": word}
        self._way = port.identity(
            None, claims, "user", "set_status", request, expect="done"
        )
        self.answer: Any = None
        self.is_true = False
        #: What the next step is: a wait for others, or a change of the account.
        self.waits = self.sets = False
        self.go_on()

    @property
    def is_done(self) -> bool:
        return self.answer is not None

    @property
    def said_yes(self) -> bool:
        return self.is_done and not isinstance(self.answer, Exception)

    def takes(self, turns: int) -> None:
        """Up to ``turns`` requests, until this call has to wait for another one."""
        for _ in range(turns):
            if self.is_done or self.waits:
                return
            self.go_on()

    @property
    def is_honest(self) -> bool:
        """Whether nobody was told what was not so."""
        return self.is_true or not self.said_yes

    def go_on(self) -> None:
        try:
            step = self._way.send(None)
            self.waits, self.sets = step.waits, step.sets
        except StopIteration as end:
            self.answer = end.value
            #: Whoever hears an answer finds the account as it says.
            told = end.value["status"]
            settled = self.world.is_true and not self.is_awaited
            self.is_true = settled and told == self.world.status
        except (IdentityUnavailable, IdentityRefused) as fault:
            self.answer = fault

    @property
    def is_awaited(self) -> bool:
        """Whether a call is written down that others wait for."""
        return bool(disabling._still_running(self.world.marks, self.world.now_ms))


def alone(world: World, word: str) -> Running:
    """The whole call, with nobody beside it."""
    call = Running(world, word)
    while not call.is_done:
        if call.waits:
            _time_goes_by(world)
        call.go_on()
    return call


def orders(steps: int, turns: int) -> Iterator[tuple[int, ...]]:
    """How many requests each call does before the other one is on, for ``turns`` turns."""
    if not turns:
        yield ()
        return
    for first in range(steps + 1):
        for rest in orders(steps, turns - 1):
            yield (first, *rest)


def overlapping(calls: Sequence[Running], order: Sequence[int]) -> None:
    """Both calls to their ends; ``order`` names the lengths of the turns."""
    for turn, length in enumerate(order):
        calls[turn % 2].takes(length)
    _come_late(calls[0].world)
    while left := [call for call in calls if not call.is_done]:
        if all(call.waits for call in left):
            _time_goes_by(calls[0].world)
        min(left, key=lambda call: call.waits).go_on()
    _come_late(calls[0].world)


def _time_goes_by(world: World) -> None:
    """Everybody waits: what is late comes now, or never."""
    _come_late(world)
    world.now_ms += _OVER_MS // 4


def _come_late(world: World) -> None:
    while world.late:
        try:
            world.late.pop(0)()
        except IdentityRefused:
            continue


def _asyncio(wait: Callable[[float], Any]) -> SimpleNamespace:
    """What the module takes from asyncio, with the waits of the test."""
    return SimpleNamespace(sleep=wait, timeout=lambda _s: contextlib.nullcontext())


@pytest.fixture
def by_hand(monkeypatch: pytest.MonkeyPatch) -> Callable[[], World]:
    """Makes worlds whose waits and clock are driven by the test."""
    held: list[World] = []

    async def wait(_seconds: float) -> None:
        await Step(waits=True)

    async def let_others(_turn: int) -> None:
        await Step()

    def world() -> World:
        held[:] = [World()]
        return held[0]

    monkeypatch.setattr(disabling, "asyncio", _asyncio(wait))
    monkeypatch.setattr(disabling, "_let_others", let_others)
    monkeypatch.setattr(disabling, "_now_ms", lambda: held[0].now_ms)
    monkeypatch.setattr(disabling, "_WAITS", 6)
    return world


@pytest.fixture
def time_flies(monkeypatch: pytest.MonkeyPatch) -> None:
    """A call that waits for a stopped one finds its time over at once."""
    clock = [1_000_000]

    async def wait(seconds: float) -> None:
        clock[0] += int(seconds * 1000)
        await asyncio.sleep(0)

    monkeypatch.setattr(disabling, "asyncio", _asyncio(wait))
    monkeypatch.setattr(disabling, "_now_ms", lambda: clock[0])
