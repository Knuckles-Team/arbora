"""A use case is judged by facts, never by wording (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios._use_case_model import PART, _answer
from tests.scenarios._use_case_parts import Asked, Part, _reach, judge
from tests.scenarios._use_case_places import Courtesy, OthersWait, counters

pytestmark = pytest.mark.spec("ARBORA-ACCEPTANCE-R007")

_STEPS = (
    CaseStep(id="look", kind="read", tool="look_up"),
    CaseStep(id="think", kind="reason", after=("look",)),
    CaseStep(id="do", kind="act", tool="change", after=("think",)),
)
_CASE = UsecaseCase.model_construct(id="a-case", question="Which one?", steps=_STEPS)
_PART = Part(_CASE, "shop/clerk", _STEPS)


def _call(tool: str, ok: bool = True) -> dict[str, Any]:
    return {"tool": tool, "ok": ok}


def _asked(**changed: Any) -> Asked:
    usual: dict[str, Any] = {
        "calls": [_call("look_up"), _call("change", ok=False), _call("change")],
        "questions": ["change"],
        "approved": {"change": [5.0]},
        "answers": ["Order ORD-4711 is late."],
        "states": ["completed"],
    }
    return Asked(**{**usual, **changed})


def _judge(asked: Asked, acted_at: tuple[float, ...] = (6.0,)) -> Any:
    reached = [{"tool": "look_up", "at": 1.0, "answer": {"id": "ORD-4711"}}]
    reached += [{"tool": "change", "at": at, "answer": {}} for at in acted_at]
    return judge([(_PART, asked)], "Which one?", reached, ["ORD-4711"])


def test_a_run_by_its_steps_passes() -> None:
    found = _judge(_asked())
    assert (found.failures, found.findings) == ([], [])


@pytest.mark.parametrize(
    ("changed", "failure"),
    [
        ({"calls": [_call("change")]}, "step look: look_up was not called"),
        ({"calls": [_call("change"), _call("look_up")]}, "step do came before look"),
        ({"questions": []}, "change acted and asked nobody"),
        ({"answers": ["It is late."]}, "the answer lacks ORD-4711"),
        ({"answers": ["ORD-4711 and ORD-9999"]}, "no tool gave ORD-9999"),
        ({"states": ["REQUEST_LIMIT"]}, "the run ended as REQUEST_LIMIT"),
        ({"error": "no end"}, "no end"),
    ],
)
def test_each_missing_fact_is_a_failure(changed: dict[str, Any], failure: str) -> None:
    assert failure in _judge(_asked(**changed)).failures


def test_a_read_that_asks_is_a_finding_and_no_failure() -> None:
    found = _judge(_asked(questions=["look_up", "change"]))
    assert found.failures == []
    assert found.findings == ["a read asked a person: look_up"]


@pytest.mark.parametrize("acted_at", [(4.0,), (6.0, 7.0)])
def test_an_effect_needs_an_approval_of_its_own(acted_at: tuple[float, ...]) -> None:
    failures = _judge(_asked(), acted_at).failures
    assert failures == ["change reached its system without an approval"]


def test_an_agent_goes_as_far_as_it_gets_without_the_others() -> None:
    left = {step.id: step for step in _STEPS}
    owners = {"look": "a", "think": None, "do": "a"}
    assert [step.id for step in _reach(left, owners, "a")] == ["look"]
    assert _reach(left, owners, None) == []


def test_the_steered_model_calls_waits_and_repeats_with_the_plan() -> None:
    orders = {"a-case/0": [{"server": "s", "tool": "change", "arguments": {}}]}
    ask = {"role": "user", "content": f"Do it. ({PART}a-case/0)"}
    request: dict[str, Any] = {"messages": [ask], "tools": [{}]}
    first = _answer(request, orders)["tool_calls"][0]
    asked = json.loads(first["function"]["arguments"])
    assert (asked["op"], asked["params"]["tool"]) == ("fleet.call", "change")
    waits = json.dumps({"code": "APPROVAL_REQUIRED", "details": {"plan_ref": "p-1"}})
    told = {"role": "tool", "tool_call_id": first["id"], "content": waits}
    request["messages"] += [{"role": "assistant", "tool_calls": [first]}, told]
    assert "waits" in _answer(request, orders)["content"]
    request["messages"].append({"role": "user", "content": "Go on."})
    [again] = _answer(request, orders)["tool_calls"]
    assert json.loads(again["function"]["arguments"])["plan_ref"] == "p-1"


def _counted(running: int, waiting: int) -> str:
    return (
        "# TYPE vllm:num_requests_running gauge\n"
        f'vllm:num_requests_running{{engine="0",model_name="m"}} {running}.0\n'
        f'vllm:num_requests_waiting{{engine="0",model_name="m"}} {waiting}.0\n'
        'vllm:num_requests_waiting_by_reason{reason="capacity"} 7.0\n'
    )


def test_the_suite_leaves_a_place_free_beside_another_client() -> None:
    now = [(0, 0)]
    room = Courtesy(4, lambda: counters(_counted(*now[0])))
    room.look()
    assert room._may_start() and room._limit is None
    now[0] = (2, 0)
    room.look()
    assert (room._limit, room.most_others) == (1, 2)
    with room.turn():
        assert not room._may_start()


def test_no_run_goes_on_while_another_client_waits() -> None:
    room = Courtesy(4, lambda: counters(_counted(4, 1)))
    room.look()
    with pytest.raises(OthersWait), room.turn():
        pass
