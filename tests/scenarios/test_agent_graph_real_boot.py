"""Five agents over three levels on a real engine (ARBORA-A2A-R043, ARBORA-CAPACITY-R756.2).

The model is steered and can be held, so the test knows who works when a person pauses,
when arbora dies and when a person stops the tree. The connectors are the released ones
before invented systems, and each call that reaches a system is counted there.
"""

from __future__ import annotations

import collections
import http.server
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from arbora.usecase.catalogue import UsecaseCase
from tests import test_real_boot as real_boot
from tests.scenarios import _use_case_model as steered
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_fleet import server_of
from tests.scenarios._use_case_named import bundled

pytestmark = [
    pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.skipif(
        not all((template._PACKS / f"{name}.gz").exists() for name in template._NAMES),
        reason="USE_CASE_PACKS names no folder with the packs of the connectors",
    ),
]

_KUMA = "uptime-kuma-agent/prompts/uptime-kuma-agent-service-reliability-engineer"
_MAIL = "listmonk-api/prompts/listmonk-mcp-operator"


def _step(name: str, agent: str, tool: str, *after: str) -> dict[str, Any]:
    connector = agent.partition("/")[0]
    asked = {"id": name, "kind": "read", "label": f"Do {name}", "tool": tool}
    return {**asked, "agent": agent, "connector": connector, "after": after}


#: Two agents, two that need one of them each, and one that needs both of these.
_CASE = UsecaseCase.model_validate(
    {
        "id": "five-agents",
        "question": "Which services and which lists are there?",
        "availability": "works_today",
        "agents": [_KUMA, _MAIL],
        "connectors": [
            {"id": "uptime-kuma-agent", "min_version": "0"},
            {"id": "listmonk-api", "min_version": "0"},
        ],
        "steps": [
            _step("services", _KUMA, "uptime_kuma_get_monitors"),
            _step("lists", _MAIL, "listmonk_get_lists"),
            _step("again", _KUMA, "uptime_kuma_get_monitors", "services"),
            _step("layouts", _MAIL, "listmonk_get_templates", "lists"),
            _step("campaigns", _MAIL, "listmonk_get_campaigns", "again", "layouts"),
        ],
    }
)
_TOOLS = {step.label: step for step in _CASE.steps}
_SECOND = {"Do again", "Do layouts"}


class _Model(steered._Handler):
    """Notes which step asks; the second level waits until the test lets it go on."""

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        messages = request["messages"]
        told = " ".join(steered._text(m) for m in messages if m["role"] == "user")
        [name] = steered._STEP.findall(told) or ["the answer"]
        after_call = any(m["role"] == "tool" for m in messages)
        if name not in _TOOLS or after_call:
            return {"role": "assistant", "content": f"{name}: done"}
        self.asked[name] += 1
        if name in _SECOND:
            self.may_go_on.wait(60)
        step = _TOOLS[name]
        order = {"server": server_of(step.connector), "tool": step.tool}
        call = {"op": "fleet.call", "params": {**order, "arguments": {}}}
        function = {
            "name": "act",
            "arguments": json.dumps({**call, "execute": True}),
        }
        made = {"id": f"call-{name[3:]}", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [made]}


@contextmanager
def _gated(port: int, _orders: Path) -> Iterator[None]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Model)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        _Model.may_go_on.set()
        server.shutdown()
        server.server_close()


def _until(
    person: Any, true: Callable[[], bool], what: str, seconds: float = 120
) -> None:
    """Wait, and meanwhile say yes to each question of the agents."""

    def look() -> bool:
        for question in person.waiting():
            person.approve(question["approval_id"])
        return true()

    try:
        real_boot._wait(look, timeout=seconds, what=what, logs=None)
    except AssertionError:
        # Who works now, and what each step made of the model.
        print(json.dumps(_running(person), indent=1), dict(_Model.asked))
        raise


def _begun(person: Any, text: str) -> dict[str, Any]:
    """A tree whose first level is done and whose second one is at the model."""
    _Model.asked.clear()
    _Model.may_go_on.clear()
    task = person.start_named(_CASE, text, "")
    _until(person, lambda: _SECOND <= set(_Model.asked), "the second level")
    return dict(task)


def _state(person: Any, task: dict[str, Any]) -> str:
    return str((person.state(task["id"], []) or {}).get("state"))


def _running(person: Any) -> dict[str, dict[str, Any]]:
    answer = person.asks.answer("capacity.agents.running", {})
    return {row["run_id"]: row for row in answer["value"]["agents"]}


def _nothing_moves(fleet: Any, seconds: float) -> None:
    before = (dict(_Model.asked), len(fleet.calls()))
    time.sleep(seconds)
    assert (dict(_Model.asked), len(fleet.calls())) == before


def _paused_over_a_restart(person: Any, fleet: Any, stack: Any) -> None:
    task = _begun(person, "Please look, and wait when I say so.")
    run = person.state(task["id"], [])["run_id"]
    person._keyed(person.asks, "agents.tasks.pause", {"run_id": run})
    _Model.may_go_on.set()
    _nothing_moves(fleet, 8)
    assert len(fleet.calls()) == 2, fleet.calls()

    stack["restart_arbora"](real_boot._kill)
    cases._until_read(stack, template._NAMES)
    # Nobody renews the holds of the dead process; the watch then leaves the tree alone.
    _nothing_moves(fleet, 130)
    assert _state(person, task) not in cases._ENDED
    assert _running(person)[run]["state"] == "paused"

    person._keyed(person.asks, "agents.tasks.resume", {"run_id": run})
    _until(
        person, lambda: _state(person, task) in cases._ENDED, "the end of the tree", 90
    )
    assert _state(person, task) == "done", person.answer_of(task["id"])
    called = collections.Counter(call["tool"] for call in fleet.calls())
    assert called == collections.Counter(step.tool for step in _CASE.steps)
    # The first level was done before the pause; nobody asked its agents again.
    assert _Model.asked["Do services"] == _Model.asked["Do lists"] == 1
    assert _Model.asked["Do campaigns"] == 1


def _stopped_in_the_middle(person: Any, fleet: Any) -> None:
    before = len(fleet.calls())
    task = _begun(person, "Please look again.")
    person.cancel(task["id"])
    _until(
        person, lambda: _state(person, task) in cases._ENDED, "the end of the tree", 30
    )
    _Model.may_go_on.set()
    _nothing_moves(fleet, 15)
    ended = person.state(task["id"], [])
    assert (ended["state"], ended["error_code"]) == ("failed", "CANCELLED"), ended
    assert _Model.asked["Do campaigns"] == 0
    assert len(fleet.calls()) == before + 2
    assert not _running(person)


@pytest.mark.spec("ARBORA-A2A-R043")
@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
def test_five_agents_over_three_levels_pause_restart_and_stop(tmp_path: Path) -> None:
    with (
        bundled([_CASE]),
        template._served(tmp_path, _gated) as (person, fleet, stack),
    ):
        _paused_over_a_restart(person, fleet, stack)
        _stopped_in_the_middle(person, fleet)
