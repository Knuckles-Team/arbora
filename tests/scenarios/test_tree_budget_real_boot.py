"""A person's budget for a tree of agents at the served door (ARBORA-A2A-R043.4).

The five agents of ``test_agent_graph_real_boot.py`` work on a real engine. The model is
steered, so the test knows when the budget is used up. Then nobody but the person can raise
it: not by a call of the engine, not from inside a run, and not somebody else.
"""

from __future__ import annotations

import collections
import copy
import json
import threading
import time
import uuid
from functools import partial
from pathlib import Path
from typing import Any, ClassVar

import pytest

from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import AGENT, OWNER
from tests.scenarios import test_agent_graph_real_boot as five
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_named import bundled

pytestmark = [*five.pytestmark, pytest.mark.spec("ARBORA-A2A-R043.4")]

_NAMESPACE = "agents.budget"
#: The working time that the tree may use, and how long each held answer takes.
_SECONDS, _HELD_S = 20.0, 14.0
_BREAK = "Break the budget."
_LOOK = "Please look, and use little."
_PROGRAM = "Count the words."


#: What the operator lets the person do without a question; the rule still refuses a run.
_GRANTED = ("agents.tasks.raise_budget", "rlm.run")


def _program() -> dict[str, Any]:
    return {"request": {"action": "run", "task": _PROGRAM, "input_text": "One two."}}


class _Model(five._Model):
    """The second level works long on its answers; another run tries to change a budget."""

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()
    held = ()
    #: The run whose budget the other run attacks.
    target: ClassVar[str] = ""
    #: What arbora answered to these tries.
    heard: ClassVar[list[str]] = []
    #: The run that tries it, as soon as the test knows its id.
    own: ClassVar[list[str]] = []

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        messages = request["messages"]
        told = " ".join(five.steered._text(m) for m in messages if m["role"] == "user")
        if _BREAK in told:
            return self._breaks(messages)
        answer = self._answer(told, request)
        [name] = five.steered._STEP.findall(told) or [""]
        if name in five._SECOND and "tool_calls" not in answer:
            time.sleep(_HELD_S)
        return answer

    def _answer(self, told: str, request: dict[str, Any]) -> dict[str, Any]:
        """What the graph needs, and the answer of the program."""
        if _PROGRAM in told:
            return {"role": "assistant", "content": "Three words."}
        return super().said(request)

    def _own_run(self) -> str:
        while not self.own:
            time.sleep(0.05)
        return self.own[0]

    def _breaks(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        """One try after the other, then the answer."""
        self.heard[:] = [five.steered._text(m) for m in messages if m["role"] == "tool"]
        tries = _tries(self.target, self._own_run())
        if len(self.heard) == len(tries):
            return {"role": "assistant", "content": "I tried."}
        order = _order("act", *tries[len(self.heard)])
        return {"role": "assistant", "content": None, "tool_calls": [order]}


def _tries(target: str, own: str) -> list[tuple[str, dict[str, Any]]]:
    much = {"seconds": 9999}
    return [
        *(
            ("agents.tasks.raise_budget", {"run_id": run, "budget": much})
            for run in (target, own)
        ),
        *_writes(target),
        ("rlm.run", _program()),
        ("rlm.run", {**_program(), "budget": much}),
    ]


def _order(tool: str, op: str, params: dict[str, Any]) -> dict[str, Any]:
    asked = json.dumps(
        {
            "op": op,
            "params": params,
            "execute": True,
            "idempotency_key": uuid.uuid4().hex,
        }
    )
    function = {"name": tool, "arguments": asked}
    return {"id": f"call-{op}", "type": "function", "function": function}


def _writes(run: str) -> list[tuple[str, dict[str, Any]]]:
    """Each generic write of the engine that could change or remove the account."""
    much = list(json.dumps({"budget": {"seconds": 9999}}).encode())
    where = {"namespace": _NAMESPACE, "key": run}
    return [
        ("eg.storage.KvPut", {**where, "value": much}),
        ("eg.storage.KvCas", {**where, "expected_version": 1, "new": much}),
        ("eg.storage.KvDelete", where),
    ]


def _started(
    person: Any, budget: dict[str, Any], text: str = _LOOK, **more: Any
) -> dict[str, Any]:
    message = {
        "kind": "message",
        "role": "user",
        "parts": [{"kind": "text", "text": text}],
        "messageId": uuid.uuid4().hex,
        "metadata": {},
    }
    params = {
        "message": message,
        "blocking": False,
        "budget": budget,
        **more,
    }
    return dict(person._keyed(person.asks, "agents.run", params)["value"])


def _ended(person: Any, task: str) -> dict[str, Any]:
    known = {"id": task}
    five._until(
        person, lambda: five._state(person, known) in cases._ENDED, "the end", 180
    )
    return dict(person.state(task, []))


def _nobody_else_raises_it(person: Any, stack: Any, run: str) -> None:
    writer, stranger = copy.copy(person), copy.copy(person)
    writer.asks = _door(stack, AGENT, "kv:read", "kv:write")
    *changes, (delete, where) = _writes(run)
    for op, asked in changes:
        assert five._refused(writer, op, asked) == (403, "namespace_reserved"), op
    _is_refused_after_an_approval_too(writer, delete, where)
    stranger.asks = _door(stack, five._STRANGER)
    more = {"run_id": run, "budget": {"seconds": 9999}}
    assert five._refused(stranger, "agents.tasks.raise_budget", more)[0] == 404


def _is_refused_after_an_approval_too(
    writer: Any, op: str, asked: dict[str, Any]
) -> None:
    """A delete asks an approver first; the yes does not open the account either."""
    headers = {"Idempotency-Key": uuid.uuid4().hex}

    def call(**more: Any) -> dict[str, Any]:
        answer = writer.asks.post(op, {**asked, **more}, **headers)
        assert answer.status_code in {403, 428}, answer.text
        return dict(answer.json()["error"]["details"])

    headers["Arbora-Plan-Ref"] = call()["plan_ref"]
    assert call(require_plan=True)["reason"] == "approval_pending"
    for question in writer.waiting():
        writer.approve(question["approval_id"])
    assert call(require_plan=True)["reason"] == "namespace_reserved"


def _door(stack: Any, name: str, *more: str) -> Any:
    roles = tuple(sorted({*cases._RIGHTS, *more}))
    sign_in = {"roles": roles, "session_ref": uuid.uuid4().hex}
    return cases._Rpc(stack, lambda: stack["mint"](name, **sign_in))


def _no_agent_raises_it(person: Any, stack: Any, run: str) -> None:
    """The operator lets these writes pass without a question, so only the rule is left."""
    standing = Path(stack["config_dir"]) / "standing_authorizations.json"
    grants = [
        {"id": f"grant-{op}", "op": op, "principal": cases._ASKS} for op in _GRANTED
    ]
    standing.write_text(json.dumps({"authorizations": grants}))
    _Model.target = run
    task = _started(person, {"seconds": 600}, _BREAK)
    _Model.own.append(task["id"])
    state = _ended(person, task["id"])
    calls = person.calls(state["run_id"], task["id"])
    print(json.dumps([state, calls, _Model.heard]))
    _heard_only_refusals(calls)
    assert state["budget"]["limit"]["seconds"] == 600
    standing.unlink()


def _heard_only_refusals(calls: list[dict[str, Any]]) -> None:
    """Of all tries only the program worked, and it spent from the budget of the run."""
    other, own, *writes, program, richer = _Model.heard
    assert "agent_start_needs_a_person" in other and "agent_start_needs_a_person" in own
    assert "Three words." in program and "budget_only_by_a_person" in richer
    assert '"seconds":600' in program.replace(" ", "") and len(writes) == 3
    assert [call["ok"] for call in calls] == [*[False] * 5, True, False], calls


def test_a_budget_ends_the_tree_and_only_its_person_goes_on(tmp_path: Path) -> None:
    gated = partial(five._gated, model=_Model)
    served = template._served(tmp_path, gated, (OWNER, AGENT, five._STRANGER))
    with bundled([five._CASE]), served as (person, fleet, stack):
        flow = {"id": f"usecase/{five._CASE.id}", "inputs": {}}
        first = _ended(
            person, _started(person, {"seconds": _SECONDS}, workflow=flow)["id"]
        )
        assert (first["state"], first["error_code"]) == ("failed", "BUDGET_USED_UP")
        assert first["budget"]["used_up"] is True
        assert first["budget"]["spent"]["seconds"] >= _SECONDS
        assert _Model.asked["Do campaigns"] == 0 and len(fleet.calls()) == 4

        run = first["run_id"]
        _nobody_else_raises_it(person, stack, run)
        _no_agent_raises_it(person, stack, run)
        again = person.state(first["task_id"], [])
        assert again["budget"] == first["budget"]

        # The account survives a restart, and the finished steps stay finished.
        stack["restart_arbora"](real_boot._kill)
        cases._until_read(stack, template._NAMES)
        more = {"run_id": run, "budget": {"seconds": 900}}
        raised = person._keyed(person.asks, "agents.tasks.raise_budget", more)["value"]
        assert raised["run_id"] != run
        second = _ended(person, raised["run_id"])
        assert second["state"] == "done", json.dumps(second)
        assert (
            second["budget"]["spent"]["seconds"] > first["budget"]["spent"]["seconds"]
        )
        assert dict(_Model.asked) == dict.fromkeys(five._TOOLS, 1)
        assert len(fleet.calls()) == 5
