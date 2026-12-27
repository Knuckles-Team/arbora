"""A turn that works longer than one sign-in lasts, on a real engine (ARBORA-ACP-R001.11.17).

The tokens live for seconds and the command of the folder for longer, as a long build does
with the usual five minutes of a token.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import acp
import pytest

from tests.acp._folder_person import FolderPerson, ask, open_folder, window
from tests.acp._signed_in_door import ANN, SignedIn, signed_in_door
from tests.acp._steered_coder import person, step
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, PAGE_CLIENT, _linked_person
from tests.test_real_boot_governance import PERSON_ROLES, Door
from tests.test_real_boot_run_delegation import _status

pytestmark = [
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-ACP-R001.11.17"),
]
TOKEN_S, COMMAND_S, RENEWED_EVERY_S = 20, 50, 5


@pytest.fixture(scope="module")
def door(tmp_path_factory: Any) -> Any:
    with signed_in_door(tmp_path_factory.mktemp("long-turn")) as served:
        yield served


def _short(door: SignedIn) -> Callable[[], dict[str, str]]:
    """A sign-in that is renewed for each request and ends after a few seconds."""

    def proof() -> dict[str, str]:
        token = door.issuer.token(
            ANN, ttl=TOKEN_S, roles=PERSON_ROLES, client=PAGE_CLIENT, session_ref="long"
        )
        return {"Authorization": f"Bearer {token}"}

    return proof


@contextlib.asynccontextmanager
async def _renewing(conn: Any, session: str) -> AsyncIterator[None]:
    """What a terminal does beside a turn: it asks something small with its new sign-in."""

    async def renew() -> None:
        while True:
            await asyncio.sleep(RENEWED_EVERY_S)
            await conn.ext_method("session/standing", {"sessionId": session})

    beside = asyncio.create_task(renew())
    try:
        yield
        assert not beside.done(), beside.exception()
    finally:
        beside.cancel()
        await asyncio.gather(beside, return_exceptions=True)


def _long_command(*after: dict[str, Any]) -> str:
    wait = step("run_command", command="sleep", args=[str(COMMAND_S)])
    return person("build it", wait, *after)


async def test_a_turn_works_on_after_its_first_sign_in_has_ended(door, tmp_path):
    ann = FolderPerson(tmp_path, "allow_once", "allow_once")
    made = step("run_command", command="touch", args=["built"])
    async with window(door.url, _short(door), ann) as conn:
        session = await open_folder(conn, tmp_path)
        async with _renewing(conn, session):
            ended = await ask(conn, session, _long_command(made))
        assert ended.stop_reason == "end_turn"
        assert (tmp_path / "built").exists()


async def _ended_for_the_sign_in(ann: FolderPerson, turn: asyncio.Task[Any]) -> None:
    await _until(lambda: ann.notices, "the connection said no reason", TOKEN_S + 30)
    [(method, said)] = ann.notices
    assert (method, said["reason"]) == ("connection/ended", "sign_in_ended")
    ann.notices.clear()
    with pytest.raises((acp.RequestError, ConnectionError)):
        await turn


@pytest.mark.spec("ARBORA-ACP-R001.11.18")
async def test_a_turn_works_on_when_nobody_renews_its_sign_in(door, tmp_path):
    """The laptop is closed during a long command, and opened after its end."""
    ann = FolderPerson(tmp_path, "allow_once", "allow_once")
    made = step("run_command", command="touch", args=["built"])
    async with window(door.url, _short(door), ann) as conn:
        session = await open_folder(conn, tmp_path, place="desk")
        turn = asyncio.create_task(ask(conn, session, _long_command(made)))
        await _ended_for_the_sign_in(ann, turn)
    [command] = ann.ran.values()
    await command
    ann.updates.clear()
    async with window(door.url, door.proof(ANN), ann) as conn:
        told = await conn.load_session(
            cwd=str(tmp_path), session_id=session, arbora={"place": "desk"}
        )
        assert told.field_meta["arbora"]["running"] is True
        await _until(lambda: ann.notices, "the end of the turn was not told")
        ended = {"sessionId": session, "stopReason": "end_turn"}
        assert ann.notices == [("session/turn_ended", ended)]
        assert "Done. " in ann.said() and len(ann.ran) == len(ann.questions) == 2
        assert (tmp_path / "built").exists()
        # The history has every step, and the session goes on.
        ann.updates.clear()
        assert (await ask(conn, session, person("more"))).stop_reason == "end_turn"
    async with window(door.url, door.proof(ANN), ann) as conn:
        ann.updates.clear()
        told = await conn.load_session(cwd=str(tmp_path), session_id=session)
        assert "running" not in told.field_meta["arbora"]
        states = [one["state"] for one in told.field_meta["arbora"]["effects"]]
        titles = [one.title for one in ann.cards]
        assert "run_command touch built" in titles, titles
        assert any(f"sleep {COMMAND_S}" in one for one in titles), titles
        assert states == []


@pytest.mark.spec("ARBORA-ACP-R001.11.18")
async def test_a_turn_that_ends_while_nobody_is_there_is_in_the_history(door, tmp_path):
    ann = FolderPerson(tmp_path)
    door.model.held.clear()
    asked = len(door.model.seen)
    async with window(door.url, door.proof(ANN), ann) as conn:
        session = await open_folder(conn, tmp_path, place="desk")
        turn = asyncio.create_task(ask(conn, session, person("say it")))
        await _until(lambda: len(door.model.seen) > asked, "the model was not asked")
        assert _state(door) == "active"
    await asyncio.gather(turn, return_exceptions=True)
    door.model.held.set()
    await _until(lambda: _state(door) == "done", f"no end: {_newest_run(door)}")
    async with window(door.url, door.proof(ANN), ann) as conn:
        ann.updates.clear()
        # The turn ends a moment after its record, so it can still be handed over here.
        told = await conn.load_session(
            cwd=str(tmp_path), session_id=session, arbora={"place": "desk"}
        )
        if told.field_meta["arbora"].get("running"):
            await _until(lambda: ann.notices, "the end of the turn was not told")
        assert "Done. " in ann.said()


async def _disabled(door: SignedIn) -> contextlib.AbstractAsyncContextManager[None]:
    """Ann has no account from here on, and has it back at the end."""
    who = await _linked_person(door.stack, ANN)

    @contextlib.asynccontextmanager
    async def without_account() -> AsyncIterator[None]:
        await _status(door.stack, who, "disabled")
        try:
            yield
        finally:
            await _status(door.stack, who, "active")

    return without_account()


def _refusals(door: SignedIn) -> int:
    """How often a run was refused; the log hides the reason, the person reads it."""
    return str(door.stack["logs"]()).count("RunWorkerRefused")


def _newest_run(door: SignedIn) -> Any:
    reader = Door(door.stack, lambda: door.token(ANN))
    runs = reader.answer("agents.tasks.list", {"limit": 100})["value"]["items"]
    return max(runs, key=lambda run: run["updated_at_ms"])


def _state(door: SignedIn) -> str:
    return str(_newest_run(door)["state"])


async def _until(seen: Callable[[], Any], what: str, seconds: float = 60) -> None:
    end = asyncio.get_running_loop().time() + seconds
    while not seen():
        assert asyncio.get_running_loop().time() < end, what
        await asyncio.sleep(0.2)


async def test_a_person_disabled_in_the_middle_ends_the_turn_by_name(door, tmp_path):
    ann = FolderPerson(tmp_path, "allow_once")
    made = person("build it", step("run_command", command="touch", args=["built"]))
    door.model.thinks.clear()
    asked, before = len(door.model.seen), _refusals(door)
    async with window(door.url, door.proof(ANN), ann) as conn:
        session = await open_folder(conn, tmp_path, place="desk")
        turn = asyncio.create_task(ask(conn, session, made))
        await _until(lambda: len(door.model.seen) > asked, "the model was not asked")
        async with await _disabled(door):
            await _until(lambda: ann.notices, "the connection said no reason")
            door.model.thinks.set()
            with pytest.raises((acp.RequestError, ConnectionError)):
                await turn
            [(method, said)] = ann.notices
            assert (method, said["reason"]) == ("connection/ended", "PERSON_REFUSED")
            assert "disabled" in said["message"]
            await _until(lambda: _refusals(door) > before, "no step was refused")
    # A disabling refuses the sign-ins of its next seconds.
    await asyncio.sleep(32)
    await _until(
        lambda: "PERSON_DISABLED" in json.dumps(_newest_run(door)),
        f"the run did not end by name: {_newest_run(door)}",
    )
    assert (ann.questions, (tmp_path / "built").exists()) == ([], False)
