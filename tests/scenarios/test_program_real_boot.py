"""``rlm.run`` over a large text on a served arbora (ARBORA-A2A-R043.11).

The served host binds every port of a run. A program is no run, so this shows that it works
there: first for a person, then for an agent, which spends from its own tree.
"""

from __future__ import annotations

import json
import uuid
from functools import partial
from pathlib import Path
from typing import Any, ClassVar

import pytest

from arbora.api.http.routes import MAX_BODY_BYTES
from tests.scenarios import test_agent_graph_real_boot as five
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_tree_budget_real_boot as budgets
from tests.scenarios import test_use_cases as cases

pytestmark = [*five.pytestmark, pytest.mark.spec("ARBORA-A2A-R043.11")]

_TASK = "Which word stands at the end?"
_ASK = "Let a program look at the text."
_LAST = "marigold"
#: Far more than one part that the program reads at once.
_TEXT = "leaf " * 60_000 + _LAST


def _program(text: str = _TEXT) -> dict[str, Any]:
    return {"request": {"action": "run", "task": _TASK, "input_text": text}}


class _Model(five._Model):
    """Reads the end of the text with the tool of the program, and says what stands there."""

    prompts: ClassVar[list[str]] = []
    heard: ClassVar[list[str]] = []

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        text = five.steered._text
        messages = request["messages"]
        told = " ".join(text(m) for m in messages if m["role"] == "user")
        answers = [text(m) for m in messages if m["role"] == "tool"]
        if _TASK in told:
            self.prompts.append(told)
            return self._reads(answers)
        self.heard[:] = answers
        if answers:
            return {"role": "assistant", "content": "The program answered."}
        call = budgets._order("act", "rlm.run", _program())
        return {"role": "assistant", "content": None, "tool_calls": [call]}

    def _reads(self, answers: list[str]) -> dict[str, Any]:
        if answers:
            return {"role": "assistant", "content": answers[-1].split()[-1]}
        where = json.dumps({"start": len(_TEXT) - 100})
        function = {"name": "read_input", "arguments": where}
        call = {"id": "call-read", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [call]}


def _allow(stack: Any) -> None:
    """The person may run programs without a question each time."""
    row = {"id": "grant-program", "op": "rlm.run", "principal": cases._ASKS}
    standing = Path(stack["config_dir"]) / "standing_authorizations.json"
    standing.write_text(json.dumps({"authorizations": [row]}))


def _is_answered(value: dict[str, Any]) -> None:
    assert value["ok"] and value["result"] == _LAST, value
    assert value["usage"]["input_tokens"] > 0 and value["usage"]["requests"] == 2
    assert value["limit_reached"] is None


def _too_large_is_refused_by_name(person: Any) -> None:
    asked = _program("a" * (MAX_BODY_BYTES + 1))
    answer = person.asks.post("rlm.run", asked)
    assert answer.status_code == 413, answer.text
    refused = answer.json()["error"]
    assert refused["code"] == "PAYLOAD_TOO_LARGE"
    assert refused["details"] == {"field": "request", "limit": MAX_BODY_BYTES}
    task = {"request": {"action": "run", "task": "a" * 10_001}}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    answer = person.asks.post("rlm.run", task, **key)
    assert answer.status_code == 400, answer.text
    details = answer.json()["error"]["details"]
    assert details["field"] == "request.task" and "10000" in details["reason"]


def test_a_person_and_an_agent_ask_about_a_large_text(tmp_path: Path) -> None:
    gated = partial(five._gated, model=_Model)
    with template._served(tmp_path, gated) as (person, _fleet, stack):
        _allow(stack)
        asked = {**_program(), "budget": {"tokens": 10**6}}
        value = person._keyed(person.asks, "rlm.run", asked)["value"]
        _is_answered(value)
        # The text itself was in no prompt; the program read the part that it needed.
        assert max(map(len, _Model.prompts)) < 2_000
        spent = value["budget"]["spent"]["tokens"]
        assert spent >= value["usage"]["input_tokens"] + value["usage"]["output_tokens"]

        task = budgets._started(person, {"tokens": 10**6}, _ASK)
        state = budgets._ended(person, task["id"])
        assert state["state"] == "done", json.dumps(state)
        [heard] = _Model.heard
        _is_answered(json.loads(heard)["result"]["value"])
        # The run asked the model twice itself; the program spent the rest from its tree.
        assert state["budget"]["spent"]["tokens"] > spent
        _too_large_is_refused_by_name(person)
