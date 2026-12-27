"""What the history keeps of the steps in the folder of a person."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartStartEvent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)

from arbora.a2a.kept_steps import as_lines, read_steps, steps_of
from arbora.a2a.run_events import RunEventObserver
from arbora.acp.folder_sessions import PastTurn
from arbora.acp.kept_steps import FolderSteps
from arbora.acp.run_updates import kept_card
from arbora.acp.stored_sessions import _shown_again
from arbora.agent_runs import _shown_and_kept
from arbora.api.invoke.screening import screen_settings
from arbora.core.call_secrets import call_secrets, current_secrets
from arbora.core.settings import RuntimeConfig

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.15")
REFUSED = '{"error": "client_capability_refused", "reason": "person_refused"}'


async def _kept(*calls: tuple[str, dict[str, Any], str]) -> list[dict[str, Any]]:
    """The events of a run in a folder that made ``calls``, as the log gets them."""
    drafts: list[dict[str, Any]] = []

    async def publish(draft: dict[str, Any]) -> None:
        drafts.append(draft)

    observer = RunEventObserver(
        publish,
        task_id="t",
        context_id="c",
        screen=screen_settings(RuntimeConfig()),
        steps=FolderSteps(),
    )
    for number, (tool, args, answer) in enumerate(calls):
        name = f"c{number}"
        await observer(FunctionToolCallEvent(ToolCallPart(tool, args, name)))
        await observer(FunctionToolResultEvent(ToolReturnPart(tool, answer, name)))
    return drafts


async def test_a_step_with_a_file_keeps_its_place_and_size_and_never_its_text():
    text = "the text of the file"
    edit = {"path": "a.py", "old_text": text, "new_text": f"{text}!"}
    drafts = await _kept(
        ("read_file", {"path": "a.py"}, text),
        ("edit_file", edit, "written: a.py"),
        ("write_file", {"path": "b.py", "content": text}, REFUSED),
        ("apply_patch", {"patch": text}, '{"error": "x", "reason": "no_match"}'),
    )
    assert text not in json.dumps(drafts)
    read, edited, refused, failed = steps_of(drafts)
    assert (read.args, read.result) == ('{"path": "a.py"}', "20 characters, not kept")
    assert json.loads(edited.args)["characters"] == {"old_text": 20, "new_text": 21}
    states = [one.state for one in (read, edited, refused, failed)]
    assert states == ["done", "done", "refused", "failed"]
    assert refused.result == "person_refused"
    assert as_lines([refused])[0].endswith(": refused (person_refused)")
    assert kept_card(refused, 0).content[0].content.text == "You said no."


async def test_a_command_keeps_the_ends_of_its_output_and_says_what_is_left_out():
    [step] = steps_of(
        await _kept(
            ("run_command", {"command": "make", "args": ["-j8"]}, "a" * 9000 + "end")
        )
    )
    assert json.loads(step.args) == {"command": "make -j8"}
    assert "[cut: 5403 characters left out here]" in step.result
    assert step.result.startswith("aaa") and step.result.endswith("end")


async def test_nothing_of_a_secret_file_is_kept_and_a_known_secret_is_masked():
    command = {"command": "cat", "args": [".env"]}
    with call_secrets():
        current_secrets().learn(["hunter two"])
        opened, printed = steps_of(
            await _kept(
                ("run_command", command, "KEY=abc"),
                ("run_command", {"command": "x"}, "it is hunter two"),
            )
        )
    assert "abc" not in opened.result and "hunter" not in printed.result


async def test_a_step_without_its_end_is_unknown():
    drafts = await _kept(("run_command", {"command": "make"}, "ok"))
    [step] = steps_of(drafts[:1])
    assert (step.state, kept_card(step, 3).status) == ("unknown", "failed")


async def test_the_words_before_a_step_stand_before_it_in_the_history():
    drafts = await _kept(("read_file", {"path": "a.py"}, "x"), ("ask", {}, "y"))
    said = {"artifact": {"parts": [{"kind": "text", "text": "I look."}]}}
    first, second = steps_of([said, said, *drafts])
    assert (first.before, second.before) == ("I look.I look.", "")
    turn = PastTurn("do it", "Done.", [first, second])
    shown = [one.session_update for one in _shown_again(turn, 0)]
    assert shown == [
        "user_message_chunk",
        "agent_message_chunk",
        "tool_call",
        "tool_call",
        "agent_message_chunk",
    ]


async def test_a_call_inside_a_program_names_its_program():
    drafts = await _kept(("read_file", {"path": "a.py"}, "x"))
    data = drafts[0]["message"]["parts"][0]["data"]
    data |= {"parentToolCallId": "p1", "seq": 2}
    [step] = steps_of(drafts)
    card = kept_card(step, 0)
    about = {"history": True, "state": "done", "parent": "0:p1", "seq": 2}
    assert (card.tool_call_id, card.field_meta["arbora"]) == ("0:c0", about)


async def test_a_history_that_can_not_be_read_says_so():
    class Log:
        async def read(self, _item: Any, _after: int) -> list[Any]:
            raise RuntimeError("gone")

    assert await read_steps(Log(), {}) == ([], False)


async def test_an_event_is_kept_also_when_nobody_can_be_shown_it():
    kept: list[Any] = []

    async def show(_event: Any) -> None:
        raise ConnectionError

    async def keep(event: Any) -> None:
        kept.append(event)

    event = PartStartEvent(index=0, part=TextPart("x"))
    with pytest.raises(ConnectionError):
        await _shown_and_kept(show, keep, event)
    assert kept == [event]
