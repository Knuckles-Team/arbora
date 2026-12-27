"""Work in the folder of a person through a running arbora (ARBORA-ACP-R001.11).

A real engine and the served process; only the model is steered.
"""

from __future__ import annotations

import asyncio
import json
from functools import partial
from typing import Any

import acp
import pytest

from tests.acp._folder_person import (
    FolderPerson,
    ask,
    digest_of,
    open_folder,
    window,
)
from tests.acp._steered_coder import coder_model, person, step
from tests.test_real_anonymous_boot import _agent_is_set_up, anonymous_boot
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    _finished_pack,
    _free_port,
)

pytestmark = [
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-ACP-R001.11"),
]


@pytest.fixture(scope="module")
def door(tmp_path_factory: Any) -> Any:
    """The served arbora of one local person, with a model that follows orders."""
    _finished_pack()
    port = _free_port()
    models = [
        {
            "id": "boot-model",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_key_env": "SIMULATOR_PLACEHOLDER",
        }
    ]
    root = tmp_path_factory.mktemp("central-door")
    with (
        coder_model(port) as model,
        anonymous_boot(root, CHAT_MODELS=json.dumps(models)) as stack,
    ):
        _agent_is_set_up(stack)
        yield {**stack, "model": model}


@pytest.fixture
def folder(tmp_path: Any) -> Any:
    (tmp_path / "a.py").write_text("value = 1\n")
    (tmp_path / "AGENTS.md").write_text("Use tabs in this project.\n")
    return tmp_path


@pytest.mark.spec("ARBORA-ACP-R001.11.10")
async def test_the_served_process_has_the_door(door, folder):
    me = FolderPerson(folder, "allow_once", "allow_once")
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        text = person(
            "fix the value",
            step("read_file", path="a.py"),
            step("edit_file", path="a.py", old_text="1", new_text="2"),
            step("run_command", command="cat", args=["a.py"]),
        )
        ended = await ask(conn, session, text)
    assert ended.stop_reason == "end_turn"
    assert (folder / "a.py").read_text() == "value = 2\n"
    assert "value = 2" in me.said()


@pytest.mark.spec("ARBORA-BUILTIN-R097")
async def test_an_explanation_asks_nothing_and_changes_nothing(door, folder):
    """The model tries to change a file as well; the person says no."""
    me, before = FolderPerson(folder, "reject"), digest_of(folder)
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        text = person(
            "explain it and change nothing",
            step("search_files", pattern="value"),
            step("read_file", path="a.py"),
        )
        assert (await ask(conn, session, text)).stop_reason == "end_turn"
        assert me.questions == []
        change = step("write_file", path="a.py", content="value = 9\n")
        await ask(conn, session, person("and now", change))
    assert len(me.questions) == 1 and digest_of(folder) == before


class Breaks(FolderPerson):
    """The end of its commands never comes back."""

    def __init__(self, *said: Any) -> None:
        super().__init__(*said)
        self.broken = asyncio.Event()

    async def wait_for_terminal_exit(self, terminal_id: str, **_: Any) -> Any:
        self.broken.set()
        await asyncio.Event().wait()


def _asked(request: dict[str, Any]) -> str:
    """Everything that a model was sent, as one text."""
    return json.dumps(request["messages"])


@pytest.mark.spec("ARBORA-ACP-R001.11.4")
async def test_a_second_turn_knows_the_first_one(door, folder):
    me = FolderPerson(folder)
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        await ask(conn, session, person("my number is 4711"))
        door["model"].seen.clear()
        await ask(conn, session, person("which number was it"))
        other = await open_folder(conn, folder)
        [asked] = map(_asked, door["model"].seen)
        door["model"].seen.clear()
        await ask(conn, other, person("which number was it"))
    assert "my number is 4711" in asked
    # Another conversation of the same person knows nothing of it.
    assert "4711" not in " ".join(map(_asked, door["model"].seen))


@pytest.mark.spec("ARBORA-ACP-R001.11.4")
async def test_text_and_cards_come_while_the_run_works(door, folder):
    me = FolderPerson(folder)
    model = door["model"]
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        model.held.clear()
        text = person("read it", step("read_file", path="a.py"))
        turn = asyncio.create_task(ask(conn, session, text))
        try:
            async with asyncio.timeout(60):
                while not any(card.status == "completed" for card in me.cards[1:]):
                    await asyncio.sleep(0.05)
            # The run still works, and the person already sees what it did.
            assert not turn.done() and "Now read_file." in me.said()
        finally:
            model.held.set()
        await turn
    notes, *cards = me.cards
    assert "AGENTS.md" in notes.title
    # The card of the program holds the card of the one call inside of it.
    begun, ended = ["in_progress"] * 2, ["completed"] * 2
    assert [card.status for card in cards] == begun + ended
    program, inside = cards[0].tool_call_id, cards[1]
    assert inside.title == "read_file a.py"
    assert inside.field_meta["arbora"] == {"parent": program, "seq": 1}


@pytest.mark.spec("ARBORA-ACP-R001.11.5")
async def test_a_loaded_session_has_its_turns_and_no_standing_yes(door, folder):
    me = FolderPerson(folder, "allow_always")
    write = person("write it", step("write_file", path="b.py", content="b = 1\n"))
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        await ask(conn, session, write)
        assert (await conn.ext_method("session/standing", {"sessionId": session}))[
            "allowed"
        ]
    again = FolderPerson(folder, "reject")
    async with window(door["url"], lambda: door["proof"], again) as conn:
        listed = (await conn.list_sessions(cwd=str(folder))).sessions
        assert [(one.session_id, one.cwd) for one in listed] == [(session, str(folder))]
        assert listed[0].title.startswith("write it")
        loaded = await conn.load_session(cwd=str(folder), session_id=session)
        assert "write it" in again.said("user_message_chunk")
        assert "Done." in again.said()
        told = loaded.field_meta["arbora"]
        assert [one["state"] for one in told["effects"]] == ["happened"]
        assert told["leftOut"] == 0
        await ask(
            conn, session, person("more", step("write_file", path="c", content="c"))
        )
        # The yes for the session ended with it, so this write was asked for.
        assert len(again.questions) == 1 and not (folder / "c").exists()
        await conn.ext_method("session/delete", {"sessionId": session})
        assert (await conn.list_sessions(cwd=str(folder))).sessions == []
        with pytest.raises(acp.RequestError) as refused:
            await conn.load_session(cwd=str(folder), session_id=session)
    assert refused.value.data == {"reason": "unknown_session"}


def _inside_of_programs(cards: Any) -> list[Any]:
    """The steps of the history; each one is below the card of its program."""
    kept = [card for card in cards if card.field_meta["arbora"].get("history")]
    inside = [card for card in kept if card.field_meta["arbora"].get("parent")]
    programs = {card.tool_call_id for card in kept if card not in inside}
    assert {card.field_meta["arbora"]["parent"] for card in inside} == programs
    return inside


@pytest.mark.spec("ARBORA-ACP-R001.11.15", "ARBORA-ACP-R001.10.5")
async def test_the_steps_of_a_turn_come_back_and_the_next_turn_knows_them(door, folder):
    me = FolderPerson(folder, "allow_once", "reject")
    (folder / "a.py").write_text("value = 'the text of the file'\n")
    text = person(
        "look and check",
        step("read_file", path="a.py"),
        step("run_command", command="echo", args=["it", "works"]),
        step("write_file", path="b.py", content="b"),
    )
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        await ask(conn, session, text)
        door["model"].seen.clear()
        await ask(conn, session, person("what did you do"))
        known = " ".join(map(_asked, door["model"].seen))
    assert "what this run did in the folder" in known
    assert "echo it works" in known and "write_file" in known
    # The next turn knows that the person said no.
    assert "refused (person_refused)" in known
    again = FolderPerson(folder)
    async with window(door["url"], lambda: door["proof"], again) as conn:
        await conn.load_session(cwd=str(folder), session_id=session)
    cards = _inside_of_programs(again.cards)
    assert [card.field_meta["arbora"]["state"] for card in cards] == [
        "done",
        "done",
        "refused",
    ]
    assert "it works" in cards[1].content[0].content.text
    assert cards[2].content[0].content.text == "You said no."
    assert "the text of the file" not in str(again.cards)


@pytest.mark.spec("ARBORA-ACP-R001.11.6")
async def test_two_windows_answer_the_same_question_and_one_counts(door, folder):
    """The second window has to take the session, and the question of the first ends."""
    first, second = FolderPerson(folder, "allow_once"), FolderPerson(folder)
    first.may_answer.clear()
    text = person("run it", step("run_command", command="touch", args=["made"]))
    async with (
        window(door["url"], lambda: door["proof"], first) as one,
        window(door["url"], lambda: door["proof"], second) as two,
    ):
        session = await open_folder(one, folder)
        turn = asyncio.create_task(ask(one, session, text))
        await asyncio.wait_for(first.asked.wait(), 60)
        with pytest.raises(acp.RequestError) as refused:
            await two.load_session(cwd=str(folder), session_id=session)
        assert refused.value.data == {"reason": "session_open_elsewhere"}
        await two.load_session(
            cwd=str(folder), session_id=session, arbora={"take": True}
        )
        first.may_answer.set()
        # The turn that the other window had was stopped, and its history says so.
        assert second.cards[-1].title == "Stopped"
        assert (await turn).stop_reason == "cancelled"
        with pytest.raises(acp.RequestError) as gone:
            await ask(one, session, "more")
        assert gone.value.data == {"reason": "session_open_elsewhere"}
        await asyncio.sleep(1)
        assert first.ran == second.ran == {} and not (folder / "made").exists()
        assert (await ask(two, session, person("hello"))).stop_reason == "end_turn"


@pytest.mark.spec("ARBORA-ACP-R001.11.6")
async def test_a_reconnect_tells_the_state_of_each_open_effect(door, folder):
    """The line breaks while a command runs: nobody knows its end, and nobody repeats it."""

    me = Breaks(folder, "allow_once", "allow_once")
    steps = (
        step("write_file", path="b.py", content="b = 1\n"),
        step("run_command", command="touch", args=["made"]),
    )
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        turn = asyncio.create_task(ask(conn, session, person("do both", *steps)))
        await asyncio.wait_for(me.broken.wait(), 60)
    turn.cancel()
    again = FolderPerson(folder)
    async with window(door["url"], lambda: door["proof"], again) as conn:
        loaded = await conn.load_session(
            cwd=str(folder), session_id=session, arbora={"take": True}
        )
    states = [
        (one["kind"], one["state"]) for one in loaded.field_meta["arbora"]["effects"]
    ]
    assert states == [("write", "happened"), ("command", "unknown")]
    assert again.ran == {} and len(me.ran) == 1


@pytest.mark.spec("ARBORA-ACP-R001.11.10")
async def test_without_sign_in_only_the_machine_itself_works_in_a_folder(door, folder):
    """A request that came through another server says nothing about who sent it."""
    for name in ("X-Forwarded-For", "X-Real-IP", "Forwarded"):
        proof = {**door["proof"], name: "for=203.0.113.9"}
        with pytest.raises((acp.RequestError, AssertionError)) as refused:
            async with window(
                door["url"], partial(dict, proof), FolderPerson(folder)
            ) as conn:
                await open_folder(conn, folder)
        assert "loopback_only" in str(getattr(refused.value, "data", refused.value))


@pytest.mark.spec("ARBORA-ACP-R001.11.6")
async def test_a_restart_in_the_middle_repeats_nothing(door, folder):
    """Arbora ends while a command runs. Nobody knows its end, and nobody runs it again."""
    me = Breaks(folder, "allow_once")
    run = step("run_command", command="touch", args=["made"])
    async with window(door["url"], lambda: door["proof"], me) as conn:
        session = await open_folder(conn, folder)
        turn = asyncio.create_task(ask(conn, session, person("run it", run)))
        await asyncio.wait_for(me.broken.wait(), 60)
        await asyncio.to_thread(door["restart_arbora"])
    turn.cancel()
    (folder / "made").unlink()
    again = FolderPerson(folder)
    async with window(door["url"], lambda: door["proof"], again) as conn:
        loaded = await conn.load_session(
            cwd=str(folder), session_id=session, arbora={"take": True}
        )
        [effect] = loaded.field_meta["arbora"]["effects"]
        assert (effect["kind"], effect["state"]) == ("command", "unknown")
        ended = await ask(conn, session, person("what happened"))
    assert ended.stop_reason == "end_turn"
    assert again.ran == {} and again.questions == [] and not (folder / "made").exists()
