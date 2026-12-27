"""A chat starts, follows and answers a run as its linked person (R007.4 to R007.6)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.messaging.chat_intake import ChatIntake
from arbora.messaging.chat_runs import ChatRefused
from arbora.messaging.chat_text import NOT_PRIVATE, UNLINKED, parts_of
from arbora.messaging.chat_turns import IllegalTurn, TurnEvent, TurnState, transition
from arbora.messaging.models import InboundEvent, Message, SendOutcome

from ._chats import ANN, BEN, PAGE, Door, Rows, message, serving

pytestmark = pytest.mark.asyncio
_WHERE: dict[str, Any] = {"platform": "telegram", "channel_id": "7", "user_id": "7"}
ARRIVED, REFUSED = SendOutcome.ARRIVED, SendOutcome.REFUSED


def _context(call: Any) -> str:
    return str(call[2]["message"]["contextId"])


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_a_message_starts_one_run_as_its_linked_person() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    turn = message("what runs?")
    assert await chats.take(turn) and await chats.take(turn)
    await chats.idle()
    assert await chats.take(turn)
    [(who, _op, params, key)] = door.ops("agents.run")
    assert (who, key, params["blocking"]) == (ANN, turn.key, False)
    assert chats.sent == [("7", "done: what runs?")]
    # Afterwards the store holds neither what was said nor what was answered.
    assert "what runs?" not in rows.text()


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
@pytest.mark.spec("ARBORA-A2A-R040")
async def test_the_next_message_goes_on_with_the_conversation() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    await chats.link(BEN, "8")
    for number, text in enumerate(("one", "/agent assistant:writer two", "/new", "x")):
        assert await chats.take(message(text, str(number + 1)))
        await chats.idle()
    assert await chats.take(message("mine", "5", user="8"))
    await chats.idle()
    one, two, after, other = door.ops("agents.run")
    assert _context(one) == _context(two)
    assert two[2]["template"] == "assistant:writer"
    assert len({_context(one), _context(after), _context(other)}) == 3
    assert other[0] == BEN


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_messages_right_after_each_other_are_one_request() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    chats.runs._burst_s = 0.0
    door.answer = lambda _text: None
    assert await chats.take(message("begin", "1"))
    await chats.until(lambda: door.starts)
    # Three messages wait while the first run works; they become one request.
    chats.runs._burst_s = 0.01
    for number, text in ((2, "a"), (3, "b"), (4, "c")):
        assert await chats.take(message(text, str(number)))
    door.answer = lambda text: f"done: {text}"
    door.ends["task-1"] = "first"
    await chats.idle()
    assert [text for _chat, text in chats.sent] == ["first", "done: a\nb\nc"]


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_an_account_of_nobody_and_a_group_start_nothing() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    told: list[str] = []

    async def send(_origin: Any, text: str) -> SendOutcome:
        told.append(text)
        return ARRIVED

    now = [0.0]
    intake = ChatIntake(chats, send, clock=lambda: now[0])

    def event(number: int, private: bool | None) -> InboundEvent:
        said = Message(id=str(number), content="hi", channel_id="7")
        return InboundEvent(**_WHERE, content="hi", message=said, private=private)

    backend: Any = None
    for number in range(3):
        await intake(event(number, True), backend)
        await intake(event(number + 10, False), backend)
        await intake(event(number + 20, None), backend)
    assert sorted(told) == sorted([UNLINKED, NOT_PRIVATE])
    now[0] += 601
    await intake(event(30, True), backend)
    assert told[2:] == [UNLINKED]
    assert door.calls == [] and "turn:" not in rows.text()


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_without_sign_in_only_a_listed_account_starts_a_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, door = Rows(), Door(signed_in=False)
    chats = await serving(rows, door)
    intake = ChatIntake(chats, chats.runs._send)
    event = InboundEvent(**_WHERE, content="hi", private=True)
    backend: Any = None
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "telegram:8")
    await intake(event, backend)
    assert door.calls == [] and chats.sent == []
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "telegram:8, telegram:7")
    await intake(event, backend)
    await chats.idle()
    assert [call[0] for call in door.ops("agents.run")] == [""]


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
@pytest.mark.parametrize("gone", ["link", "person"])
async def test_who_is_gone_starts_nothing_and_hears_no_more(gone: str) -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    link_id = await chats.link()
    door.answer = lambda _text: None
    assert await chats.take(message("long work"))
    await chats.until(lambda: door.ops("agents.tasks.get"))
    if gone == "link":
        assert await chats.links.end(link_id)
    else:
        door.gone.add(ANN)
    door.ends["task-1"] = "the secret result"
    await chats.idle()
    assert "the secret result" not in str(chats.sent) and len(chats.sent) == 1
    is_known = await chats.take(message("again", "2"))
    assert is_known is (gone == "person")
    await chats.idle()
    assert len(door.ops("agents.run")) == 1


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_a_restart_between_message_and_run_starts_one_run() -> None:
    rows, door = Rows(), Door()
    first = await serving(rows, door)
    await first.link()
    door.refuse["agents.run"] = ChatRefused("UNAVAILABLE", {}, again=True)
    turn = message("work")
    assert await first.take(turn)
    await first.until(lambda: len(door.ops("agents.run")) > 1)
    await first.runs.leave("telegram")
    door.refuse.clear()
    second = await serving(rows, door)
    await second.idle()
    assert {call[3] for call in door.ops("agents.run")} == {turn.key}
    assert first.sent == [] and second.sent == [("7", "done: work")]


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_a_message_waits_for_an_engine_that_does_not_answer() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    rows.down = True
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        rows.down = len(waits) < 3

    said = Message(id="1", content="hi", channel_id="7")
    event = InboundEvent(**_WHERE, content="hi", message=said, private=True)
    backend: Any = None
    await ChatIntake(chats, chats.runs._send, sleep=sleep)(event, backend)
    await chats.idle()
    assert waits == [1.0, 2.0, 4.0] and chats.sent == [("7", "done: hi")]


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
async def test_a_stop_reaches_the_run_that_is_at_work() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    door.answer = lambda _text: None
    assert await chats.take(message("long work", "1"))
    assert await chats.take(message("/stop", "2"))
    await chats.idle()
    assert [call[2]["task_id"] for call in door.ops("agents.tasks.cancel")] == [
        "task-1"
    ]
    assert ("7", "The run is being stopped.") in chats.sent
    assert await chats.take(message("/stop", "3"))
    await chats.idle()
    assert chats.sent[-1] == ("7", "Nothing is at work.")


@pytest.mark.spec("ARBORA-MESSAGING-R007.5")
@pytest.mark.parametrize("may_list", [True, False])
async def test_a_question_comes_with_a_link_and_no_word_in_the_chat_decides(
    may_list: bool,
) -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    door.answer = lambda _text: None
    if not may_list:
        door.refuse["approvals.list"] = ChatRefused("SCOPE_REQUIRED", {}, again=False)
    asked = {"approval_id": "appr:1", "op": "fleet.call", "state": "open"}
    named = {"tool": "send_mail", "action_class": "send_mail", "arguments": "PRIVATE"}
    ours = {**asked, **named, "asked_by": {"agent": "assistant", "run_item": "task-1"}}
    other = {**ours, "approval_id": "appr:2", "asked_by": {"run_item": "task-9"}}
    assert await chats.take(message("send it", "1"))
    await chats.until(lambda: door.ops("agents.tasks.get"))
    door.questions = [ours, other] if may_list else [ours]
    await chats.until(lambda: chats.sent)
    [(chat, text)] = chats.sent
    assert chat == "7" and f"{PAGE}/console/approve/appr:1" in text
    assert "send_mail" in text and "PRIVATE" not in text and "decides nothing" in text
    # A yes in the chat is a message for later. It approves nothing, and it is told once.
    assert await chats.take(message("yes", "2"))
    looks = len(door.ops("agents.tasks.get"))
    await chats.until(lambda: len(door.ops("agents.tasks.get")) > looks + 3)
    assert len(chats.sent) == 1
    door.questions = []
    door.answer = lambda text: f"done: {text}"
    door.ends["task-1"] = "sent"
    await chats.idle()
    assert [text for _chat, text in chats.sent[1:]] == ["sent", "done: yes"]
    assert {call[1] for call in door.calls} == {
        "agents.run",
        "agents.tasks.get",
        "approvals.list",
    }


@pytest.mark.spec("ARBORA-MESSAGING-R007.6")
async def test_the_answer_arrives_once_in_parts_after_a_failed_send() -> None:
    rows, door = Rows(), Door()
    outcomes: list[SendOutcome] = []
    chats = await serving(rows, door, outcomes=outcomes)
    await chats.link()
    answer = "\n\n".join(f"{n} " + "word " * 300 for n in range(4))
    door.answer = lambda _text: answer
    outcomes += [ARRIVED, REFUSED, REFUSED, ARRIVED]
    assert await chats.take(message("tell"))
    await chats.idle()
    told = [text for _chat, text in chats.sent]
    assert len(told) > 2 and all(len(part) <= 1_800 for part in told)
    assert "".join(told) == answer.strip()


@pytest.mark.spec("ARBORA-MESSAGING-R007.6")
async def test_a_part_that_perhaps_arrived_is_named_and_not_repeated() -> None:
    rows, door = Rows(), Door()
    outcomes: list[SendOutcome] = []
    chats = await serving(rows, door, outcomes=outcomes)
    await chats.link()
    door.answer = lambda _text: "a" * 1_800 + "b"
    outcomes += [SendOutcome.UNKNOWN]
    assert await chats.take(message("tell"))
    await chats.idle()
    first, doubt, last = [text for _chat, text in chats.sent]
    assert (first, last) == ("a" * 1_800, "b") and "part 1" in doubt
    # A chat that takes nothing more ends its message, and nothing is tried for ever.
    outcomes += [SendOutcome.CLOSED]
    assert await chats.take(message("tell", "2"))
    await chats.idle()
    assert len(chats.sent) == 3


@pytest.mark.spec("ARBORA-MESSAGING-R007.6")
async def test_a_refused_start_says_why() -> None:
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    details = {"missing": ["topic"]}
    door.refuse["agents.run"] = ChatRefused("INVALID_ARGUMENT", details, again=False)
    assert await chats.take(message("/usecase find-a-paper"))
    await chats.idle()
    [(_chat, text)] = chats.sent
    assert text.startswith("Nothing was started") and "topic: ..." in text
    [(_who, _op, params, _key)] = door.ops("agents.run")
    assert params["workflow"] == {"id": "usecase/find-a-paper", "inputs": {}}


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
def test_a_message_takes_no_step_back() -> None:
    with pytest.raises(IllegalTurn) as refused:
        transition(TurnState.DONE, TurnEvent.STARTED)
    assert refused.value.code == "CHAT_TURN_TRANSITION_ILLEGAL"
    assert parts_of("") == ("The run has no text to show.",)
