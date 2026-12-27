"""The calls inside of a program, as the person sees them (ARBORA-ACP-R001.10.5)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ToolCallPart,
    ToolReturnPart,
)

from arbora.acp.run_updates import RunUpdates
from arbora.core.inside_calls import inside_calls_port

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.10.5")
REFUSED = '{"error": "client_capability_refused", "reason": "person_refused"}'


def _call(number: int, tool: str, state: str, **said: Any) -> dict[str, Any]:
    """What the harness tells of one call."""
    return {
        "tool_call_id": f"p__{number}",
        "name": tool,
        "parent_tool_call_id": "p",
        "seq": number,
        "state": state,
        **said,
    }


def _fleet_call(params: dict[str, Any]) -> dict[str, Any]:
    return {"op": "fleet.call", "params": params}


async def _shown(*told: tuple[str, dict[str, Any]]) -> tuple[RunUpdates, list[Any]]:
    cards: list[Any] = []

    async def send(card: Any) -> None:
        cards.append(card)

    updates = RunUpdates(send, thinking=False)
    port = inside_calls_port({"r": updates.observe}.get)
    async with port(SimpleNamespace(run_id="r")) as events:
        for kind, content in told:
            await events.publish(kind, content)
    return updates, cards


async def test_a_call_inside_of_a_program_is_a_card_below_it():
    cut = {"whole": False, "characters": 5000, "begins": "x" * 1000}
    _updates, cards = await _shown(
        ("text_delta", {"delta": "this is no call"}),
        ("tool_call", {"tool_call_id": "p", "name": "run_code", "arguments": {}}),
        ("tool_call", _call(1, "read_file", "running", arguments={"path": "a.py"})),
        ("tool_result", _call(1, "read_file", "done", result="the text of the file")),
        ("tool_call", _call(2, "run_command", "running", arguments={"command": "ls"})),
        ("tool_result", _call(2, "run_command", "done", result=cut)),
        ("tool_call", _call(3, "write_file", "running", arguments={"path": "b.py"})),
        ("tool_result", _call(3, "write_file", "waits", result={"waits_for": "x"})),
        ("tool_result", _call(3, "write_file", "done", result=REFUSED)),
        ("tool_result", _call(4, "act", "unclear", result="the line broke")),
    )
    places = [card.field_meta["arbora"] for card in cards]
    assert {place["parent"] for place in places} == {"p"}
    assert [(card.tool_call_id, card.status) for card in cards] == [
        ("p__1", "in_progress"),
        ("p__1", "completed"),
        ("p__2", "in_progress"),
        ("p__2", "completed"),
        ("p__3", "in_progress"),
        ("p__3", "failed"),
        ("p__4", "failed"),
    ]
    assert cards[0].title == "read_file a.py" and cards[1].content is None
    assert (
        cards[3]
        .content[0]
        .content.text.endswith("[cut: 4000 characters left out here]")
    )
    assert [place.get("state") for place in places[-2:]] == ["refused", "unknown"]
    assert cards[5].content[0].content.text == "You said no."


@pytest.mark.spec("ARBORA-ACP-R001.10.6")
async def test_a_call_of_arbora_says_in_one_line_what_was_asked_and_how_much_came():
    listed = {"op": "fleet.tools", "params": {"server": "mail", "limit": 5}}
    sent = {"server": "mail", "tool": "send", "arguments": {"to": "somebody"}}
    said_no = {
        "ok": False,
        "error": {"code": "APPROVAL_DENIED", "message": "for the model"},
    }
    failed = {"ok": False, "error": {"code": "NOT_FOUND", "message": "No such thing."}}
    _updates, cards = await _shown(
        ("tool_call", _call(1, "find", "running", arguments={"intent": "who\n mails"})),
        ("tool_result", _call(1, "find", "done", result={"items": [1]}, rows=1)),
        ("tool_call", _call(2, "ask", "running", arguments=listed)),
        ("tool_result", _call(2, "ask", "done", result="begins", rows=26)),
        ("tool_call", _call(3, "act", "running", arguments=_fleet_call(sent))),
        ("tool_result", _call(3, "act", "refused", result=said_no)),
        ("tool_call", _call(4, "ask", "running", arguments={"op": "runs.get"})),
        ("tool_result", _call(4, "ask", "refused", result=failed)),
        ("tool_call", _call(5, "ask", "running", arguments={"op": "runs.get"})),
        ("tool_result", _call(5, "ask", "done", result={"id": "x"})),
    )
    titles = [card.title for card in cards[::2]]
    assert titles == [
        "find who mails",
        "ask fleet.tools mail",
        "act mail send",
        "ask runs.get",
        "ask runs.get",
    ]
    came = [card.field_meta["arbora"].get("came") for card in cards[1::2]]
    assert came == ["1 row", "26 rows", None, None, "one answer"]
    texts = [card.content[0].content.text for card in cards[1::2]]
    # The answer stays in the card, and a refusal is one sentence.
    assert texts[1:4] == [
        "begins",
        "You said no, so nothing was sent.",
        "No such thing.",
    ]


async def test_a_program_that_hands_on_a_refusal_did_its_own_work():
    shown: list[Any] = []

    async def send(card: Any) -> None:
        shown.append(card)

    updates = RunUpdates(send, thinking=False)
    call = ToolCallPart("run_code", {"code": "await read_file('x')"}, "p")
    await updates.observe(FunctionToolCallEvent(call))
    answer = ToolReturnPart("run_code", REFUSED, "p")
    await updates.observe(FunctionToolResultEvent(answer))
    assert (shown[1].status, shown[1].content) == ("completed", None)


async def test_a_question_names_the_call_inside_of_the_program():
    cut = {"whole": False, "characters": 9000, "begins": "{'path': 'long.py'"}
    updates, _cards = await _shown(
        ("tool_call", _call(1, "write_file", "running", arguments={"path": "a.py"})),
        ("tool_call", _call(2, "write_file", "running", arguments=cut)),
    )
    write: Any = SimpleNamespace(method="fs/write_text_file")
    assert updates.call_of(write, {"path": "a.py"}) == "p__1"
    assert updates.call_of(write, {"path": "long.py"}) == "p__2"


async def test_only_the_watched_run_tells_its_calls():
    port = inside_calls_port({}.get)
    async with port(SimpleNamespace(run_id="below")) as events:
        assert events is None
