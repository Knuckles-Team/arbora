"""Final program scenario: the web route and a messaging channel agree (ARBORA-ACCEPTANCE-R006.8).

The browser route asks the served ``eg.query.CrossSourceQuestion`` operation over HTTP.
The chat runs the real worker of the chats with a door that answers what the same served
operation says, and the answer goes back in its parts.
The scenario compares text, citations and coverage field by field.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from arbora.testing.scenario_stack import (
    CHANNEL_ANSWER_DIFFERS,
    ScenarioRefused,
    ScenarioRun,
    ScenarioStack,
    check_same_answer,
)
from tests.messaging._chats import Door, Rows, message, serving
from tests.scenarios.conftest import scenario_stack  # noqa: F401
from tests.scenarios.test_p5_cross_source import QUESTION, ask, route_cross_source

QUESTIONS = (QUESTION,)


async def _answered(chats: Any, question: str) -> str:
    """What the chat brings for one question, its parts put together."""
    chats.sent.clear()
    assert await chats.take(message(question))
    await chats.idle()
    return "".join(text for _chat, text in chats.sent)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-ACCEPTANCE-R006.8")
async def test_web_and_messaging_return_the_same_cited_answer(
    scenario_stack: ScenarioStack,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chat starts the same run as the page, and hands its answer on unchanged."""
    stack = scenario_stack
    route_cross_source(stack, monkeypatch)
    rows, door = Rows(), Door()
    chats = await serving(rows, door)
    await chats.link()
    # The run of the chat asks the served operation; the chat never asks it itself.
    told = json.dumps(await asyncio.to_thread(ask, stack), sort_keys=True)
    door.answer = lambda _question: told
    for question in QUESTIONS:
        channel = json.loads(await _answered(chats, question))
        web = await asyncio.to_thread(ask, stack)
        check_same_answer(web, channel)
        assert web["citations"] and web["coverage"] == {"excluded": []}
    run = ScenarioRun(
        scenario_id="p5-vision-questions",
        phase="P5",
        result="passed",
        commit="0" * 40,
        requirement_ids=("ARBORA-ACCEPTANCE-R006.8",),
    )
    assert run.engine_record()["record"]["scenario_id"] == "p5-vision-questions"


@pytest.mark.spec("ARBORA-ACCEPTANCE-R006.8")
def test_a_channel_answer_that_differs_in_any_field_fails_the_scenario() -> None:
    web = {"text": "t", "citations": ["fact:1"], "coverage": {"excluded": []}}
    check_same_answer(web, dict(web))
    for changed in (
        {**web, "text": "other"},
        {**web, "citations": []},
        {**web, "coverage": {"excluded": [{"source": "s", "reason": "R"}]}},
    ):
        with pytest.raises(ScenarioRefused) as refused:
            check_same_answer(web, changed)
        assert refused.value.code == CHANNEL_ANSWER_DIFFERS
    with pytest.raises(ScenarioRefused):
        check_same_answer({"text": "t"}, {"text": "t"})
