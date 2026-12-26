"""The one model request that proposes the parts of a question (ARBORA-A2A-R045.3)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from arbora.a2a.question_parts import PartsUnusable
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server import question_split as split

PARTS = {"parts": [{"id": "a", "text": "x"}, {"id": "b", "text": "y", "needs": ["a"]}]}


class Answers:
    def __init__(self, args: Any) -> None:
        self.args, self.asked = args, 0

    def model(self, _model_id: str) -> FunctionModel:
        def answer(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.asked += 1
            if self.args is None:
                return ModelResponse(parts=[TextPart("I would rather talk.")])
            [tool] = info.output_tools
            return ModelResponse(parts=[ToolCallPart(tool.name, self.args)])

        return FunctionModel(answer)


@pytest.fixture(autouse=True)
def _model_is_set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(split, "run_config", lambda _config: {"agent_model": "test"})


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_the_model_is_asked_once_for_the_parts() -> None:
    answers = Answers(PARTS)
    found = await split.question_split(answers.model, RuntimeConfig())("Do x, then y")
    assert [(part.id, part.needs) for part in found.parts] == [("a", []), ("b", ["a"])]
    assert answers.asked == 1


@pytest.mark.spec("ARBORA-A2A-R045.3")
@pytest.mark.parametrize("args", [None, {"parts": [{"id": "a"}]}, {"plan": []}])
async def test_an_answer_of_another_form_is_not_asked_for_again(args: Any) -> None:
    answers = Answers(args)
    with pytest.raises(PartsUnusable, match="proposed no parts"):
        await split.question_split(answers.model, RuntimeConfig())("Do x, then y")
    assert answers.asked == 1


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_the_steps_that_the_operator_allows_bound_the_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_RUN_BOUNDS", '{"steps": 2}')
    with pytest.raises(PartsUnusable, match="more parts than the operator allows"):
        await split.question_split(Answers(PARTS).model, RuntimeConfig())(
            "Do x, then y"
        )


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_without_a_model_no_question_is_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(split, "run_config", lambda _config: {})
    with pytest.raises(PartsUnusable, match="no model"):
        await split.question_split(Answers(PARTS).model, RuntimeConfig())("Do x")
