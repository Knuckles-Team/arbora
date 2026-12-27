"""An open event stream ends with the right of its person (ARBORA-A2A-R001.4.1)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.application import _event_frames
from arbora.a2a.stream_standing import stream_standing
from arbora.security.people import PeopleSlot, PersonRefused
from tests.a2a._door import SignedIn

pytestmark = pytest.mark.spec("ARBORA-A2A-R001.4.1")

STARTED = 1_000


class People:
    """A directory with one person."""

    def __init__(self) -> None:
        self.scopes = {"kg:read", "kg:write"}
        self.disabled, self.ended_at = False, 0
        self.asked: list[str] = []

    async def standing_since(self, principal: str, started: int) -> Any:
        self.asked.append(principal)
        if self.disabled:
            raise PersonRefused("PERSON_REFUSED")
        if started <= self.ended_at:
            raise PersonRefused("TOKEN_SUPERSEDED")
        return SimpleNamespace(scopes=tuple(self.scopes))


class Stream:
    """An event log that always has one more event."""

    finished = False

    def __init__(self) -> None:
        self.read, self.closed = 0, False

    async def batch(self) -> list[Any]:
        self.read += 1
        return []

    async def live(self) -> None:
        await asyncio.sleep(0)

    def close(self) -> None:
        self.closed = True


def _slot(people: People) -> PeopleSlot:
    slot = PeopleSlot()
    slot.bind(people)  # type: ignore[arg-type]
    return slot


def _caller(person: str) -> Any:
    return SimpleNamespace(
        session=SimpleNamespace(actor=SimpleNamespace(person_id=person))
    )


def _lock_out(people: People) -> None:
    people.disabled = True


def _end_sessions(people: People) -> None:
    people.ended_at = STARTED


def _take_a_right(people: People) -> None:
    people.scopes.discard("kg:write")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (_lock_out, "PERSON_REFUSED"),
        (_end_sessions, "TOKEN_SUPERSEDED"),
        (_take_a_right, "TOKEN_SUPERSEDED"),
    ],
)
def test_the_stream_ends_before_its_next_batch(change: Any, code: str) -> None:
    people, stream = People(), Stream()
    admitted = stream_standing(_slot(people), _caller("usr:ada"), clock=lambda: STARTED)

    async def after_two_batches() -> None:
        await admitted()
        if stream.read == 2:
            change(people)
            await admitted()

    async def frames() -> list[bytes]:
        events: Any = stream
        opened = _event_frames(
            None, events, SignedIn().caller, "rpc-1", after_two_batches
        )
        return [frame async for frame in opened]

    [last] = asyncio.run(asyncio.wait_for(frames(), 10))
    error = json.loads(last.decode().removeprefix("data: "))["error"]
    assert (error["code"], error["data"]) == (-32001, {"code": code})
    assert (stream.read, stream.closed) == (2, True)


def test_a_new_right_ends_no_stream() -> None:
    people = People()
    admitted = stream_standing(_slot(people), _caller("usr:ada"), clock=lambda: STARTED)
    asyncio.run(admitted())  # type: ignore[arg-type]
    people.scopes.add("node:read")
    asyncio.run(admitted())  # type: ignore[arg-type]
    assert people.asked == ["usr:ada", "usr:ada"]


def test_a_service_and_a_host_without_a_directory_have_nobody_to_ask() -> None:
    people = People()
    people.disabled = True
    asyncio.run(stream_standing(_slot(people), _caller(""))())  # type: ignore[arg-type]
    asyncio.run(stream_standing(_slot(people), None)())  # type: ignore[arg-type]
    asyncio.run(stream_standing(PeopleSlot(), _caller("usr:ada"))())  # type: ignore[arg-type]
    assert people.asked == []
