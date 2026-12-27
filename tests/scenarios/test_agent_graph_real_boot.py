"""Five agents over three levels on a real engine (ARBORA-A2A-R043, ARBORA-CAPACITY-R756.2).

The model is steered and can be held, so the test knows who works when a person pauses,
when arbora dies and when a person stops the tree. The connectors are the released ones
before invented systems, and each call that reaches a system is counted there.
"""

from __future__ import annotations

import collections
import copy
import http.server
import json
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.security.local_access import issue_code
from arbora.security.role_rights import ADMINISTRATOR, role_rights
from arbora.security.scope_registry import scope_classes
from arbora.usecase.catalogue import UsecaseCase
from tests import program_calls
from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import AGENT, OWNER
from tests.scenarios import _use_case_model as steered
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_fleet import server_of
from tests.scenarios._use_case_named import bundled
from tests.scenarios._use_case_parts import Part
from tests.test_real_anonymous_boot import _agent_is_set_up, anonymous_boot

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
_STRANGER = "other-subject"


class _Model(steered._Handler):
    """Notes which step asks; the second level waits until the test lets it go on."""

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()
    steps = _TOOLS
    held: Collection[str] = _SECOND

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        messages = request["messages"]
        told = " ".join(steered._text(m) for m in messages if m["role"] == "user")
        [name] = steered._STEP.findall(told) or ["the answer"]
        after_call = any(m["role"] == "tool" for m in messages)
        if name not in self.steps or after_call:
            return {"role": "assistant", "content": f"{name}: done"}
        self.asked[name] += 1
        if name in self.held:
            self.may_go_on.wait(60)
        step = self.steps[name]
        order = {"server": server_of(step.connector), "tool": step.tool}
        call = {"op": "fleet.call", "params": {**order, "arguments": {}}}
        function = program_calls.function("act", {**call, "execute": True})
        made = {"id": f"call-{name[3:]}", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [made]}


class _Alone(_Model):
    """For one agent without a graph: it asks, looks something up, and answers."""

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        if any(message["role"] == "tool" for message in request["messages"]):
            self.asked["again"] += 1
            return {"role": "assistant", "content": "done"}
        self.asked["first"] += 1
        self.may_go_on.wait(60)
        function = program_calls.function("find", {"intent": "a list"})
        made = {"id": "call-1", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [made]}


@contextmanager
def _gated(
    port: int, _orders: Path | None = None, model: type[_Model] = _Model
) -> Iterator[None]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), model)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        model.may_go_on.set()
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


class _Two:
    """Two arbora processes on one engine, and who stands before which."""

    def __init__(self, person: Any, stack: Any) -> None:
        self.at_first, self._stack = person, stack
        self.second = {**stack, "base_url": stack["second_arbora"]()}
        cases._until_read(self.second, template._NAMES)
        # Ordinary people: no right of an administrator is in their token or directory.
        person.asks = self.door(stack, AGENT)
        self.at_second = copy.copy(person)
        self.at_second.asks = self.door(self.second, AGENT)
        self.stranger = copy.copy(person)
        self.stranger.asks = self.door(self.second, _STRANGER)
        self.administrator = copy.copy(person)
        # The group at the provider makes this person an administrator.
        rights = role_rights(list(get_registry()), scope_classes())[ADMINISTRATOR]
        roles = (real_boot.ADMINISTRATORS, *rights)
        self.administrator.asks = self.door(self.second, "a-chief", *roles)

    def door(self, stack: Any, name: str, *more: str) -> Any:
        roles = tuple(sorted({*cases._RIGHTS, *more}))
        sign_in = {"roles": roles, "session_ref": uuid.uuid4().hex}
        return cases._Rpc(stack, lambda: self._stack["mint"](name, **sign_in))


def _refused(person: Any, op_id: str, params: dict[str, Any]) -> tuple[int, Any]:
    """How arbora refuses a call; a preview that it shows first is accepted as it is."""
    headers = {"Idempotency-Key": uuid.uuid4().hex}
    answer = person.asks.post(op_id, params, **headers)
    if answer.status_code == 428:
        plan = answer.json()["error"]["details"]["plan_ref"]
        headers["Arbora-Plan-Ref"] = plan
        answer = person.asks.post(op_id, {**params, "require_plan": True}, **headers)
    assert answer.status_code != 200, f"{op_id} was allowed: {answer.text[:1500]}"
    error = answer.json()["error"]
    return answer.status_code, (error["details"] or {}).get("reason") or error["code"]


def _start_refused(person: Any) -> tuple[int, Any]:
    part = {"kind": "text", "text": "Please look."}
    message = {"kind": "message", "role": "user", "parts": [part], "metadata": {}}
    params = {"message": {**message, "messageId": uuid.uuid4().hex}, "blocking": False}
    return _refused(person, "agents.run", params)


def _are_cancelled(person: Any, *tasks: dict[str, Any]) -> None:
    real_boot._wait(
        lambda: all(_state(person, task) in cases._ENDED for task in tasks),
        timeout=45,
        what="the stop",
    )
    for task in tasks:
        ended = person.state(task["id"], [])
        assert (ended["state"], ended["error_code"]) == ("failed", "CANCELLED"), ended


def _ends_as_cancelled(person: Any, fleet: Any, *tasks: dict[str, Any]) -> None:
    _are_cancelled(person, *tasks)
    _Model.may_go_on.set()
    _nothing_moves(fleet, 8)
    assert _Model.asked["Do campaigns"] == 0
    assert not _running(person)


def _stopped_from_the_other_process(two: _Two, fleet: Any) -> None:
    task = _begun(two.at_first, "Look, and I stop you elsewhere.")
    two.at_second.cancel(task["id"])
    _ends_as_cancelled(two.at_first, fleet, task)


def _paused_from_the_other_process(two: _Two, fleet: Any) -> None:
    task = _begun(two.at_first, "Look, and I pause you elsewhere.")
    run = {"run_id": two.at_first.state(task["id"], [])["run_id"]}
    two.at_second._keyed(two.at_second.asks, "agents.tasks.pause", run)
    _Model.may_go_on.set()
    _nothing_moves(fleet, 8)
    two.at_second._keyed(two.at_second.asks, "agents.tasks.resume", run)
    _until(
        two.at_first, lambda: _state(two.at_first, task) in cases._ENDED, "the end", 90
    )
    assert _state(two.at_first, task) == "done", two.at_first.answer_of(task["id"])
    # The process that worked on it went on; the other one did not begin it again.
    assert dict(_Model.asked) == dict.fromkeys(_TOOLS, 1)


def _only_its_person_and_an_administrator(two: _Two, fleet: Any) -> None:
    task = _begun(two.at_first, "Look, and nobody else stops you.")
    run = {"run_id": two.at_first.state(task["id"], [])["run_id"]}
    stranger, administrator = two.stranger, two.administrator
    absent = (404, "NOT_FOUND")
    assert _refused(stranger, "agents.tasks.cancel", {"task_id": task["id"]}) == absent
    assert _refused(stranger, "agents.tasks.pause", run) == absent
    everybody = {"scope": "all"}
    assert _refused(stranger, "agents.autonomy.stop", everybody)[0] == 403
    # The stop of all their own agents is no stop of anybody else's.
    stranger._keyed(stranger.asks, "agents.autonomy.stop", {})
    stranger._keyed(stranger.asks, "agents.autonomy.lift", {})

    administrator._keyed(administrator.asks, "agents.tasks.pause", run)
    assert _refused(stranger, "agents.tasks.resume", run) == absent
    assert _running(two.at_first)[run["run_id"]]["state"] == "paused"
    administrator._keyed(administrator.asks, "agents.tasks.resume", run)
    assert _running(two.at_first)[run["run_id"]]["state"] == "running"
    # The stop of one step, by its own id, is found by the tree of somebody else too.
    row = next(
        row
        for row in _running(two.at_first).values()
        if row["parent_run_id"] and row["agent_id"] == template._READER
    )
    step, stopped = row["run_id"], {"task_id": row["work_item_id"]}
    administrator._keyed(administrator.asks, "agents.tasks.cancel", stopped)
    real_boot._wait(
        lambda: step not in _running(two.at_first), timeout=45, what="the step's stop"
    )
    assert run["run_id"] in _running(two.at_first)
    told = administrator._keyed(
        administrator.asks, "agents.tasks.cancel", {"task_id": task["id"]}
    )["value"]
    assert set(told["metadata"]["arbora"]) <= {"stopRequested"}, told
    assert not told.get("artifacts") and not told.get("history"), told
    _ends_as_cancelled(two.at_first, fleet, task)


def _all_agents_stopped(two: _Two, fleet: Any, by: Any, scope: str) -> None:
    """One act ends the runs of both processes, and none starts until it is lifted."""
    here = _begun(two.at_first, "Look here.")
    there = _begun(two.at_second, "Look there.")
    by._keyed(by.asks, "agents.autonomy.stop", {"scope": scope})
    _ends_as_cancelled(two.at_first, fleet, here, there)
    for person in (two.at_first, two.at_second):
        assert _start_refused(person) == (403, "agents_stopped")
    if scope == "all":
        own = two.at_first
        own._keyed(own.asks, "agents.autonomy.lift", {})
        assert _start_refused(own) == (403, "agents_stopped")
    by._keyed(by.asks, "agents.autonomy.lift", {"scope": scope})
    # A process may know the old answer for one more second.
    time.sleep(1.5)
    _stopped_in_the_middle(two.at_second, fleet)


@pytest.mark.spec("ARBORA-CAPACITY-R756.5")
@pytest.mark.spec("ARBORA-CAPACITY-R756.6")
@pytest.mark.spec("ARBORA-OPS-R022.2.36")
def test_people_control_runs_of_another_process_and_only_their_own(
    tmp_path: Path,
) -> None:
    served = template._served(tmp_path, _gated, (OWNER, AGENT, _STRANGER))
    with bundled([_CASE]), served as (person, fleet, stack):
        two = _Two(person, stack)
        _stopped_from_the_other_process(two, fleet)
        _paused_from_the_other_process(two, fleet)
        _only_its_person_and_an_administrator(two, fleet)
        _all_agents_stopped(two, fleet, two.at_second, "own")
        _all_agents_stopped(two, fleet, two.administrator, "all")


def _local_person(url: str, secret: str) -> Any:
    """The one person of an arbora without sign-in, before one of its processes."""
    person = object.__new__(cases._Person)
    door = {"base_url": url, "logs": lambda: ""}
    person.asks = person.decides = cases._Rpc(door, lambda: secret)
    return person


def _page_at(port: int) -> dict[str, str]:
    return {
        "ENABLE_WEB_UI": "True",
        "WEBUI_AUTH_MODE": "none",
        "ARBORA_WEBUI_PORT": str(port),
    }


class _Page:
    """The local person on the page of one process: programs can not send this."""

    def __init__(self, port: int, root: Path) -> None:
        url = f"http://127.0.0.1:{port}"
        code = issue_code(port, root / "xdg-data" / "arbora" / "access")
        self._client = httpx.Client(
            base_url=url, headers={"origin": url}, timeout=120, trust_env=False
        )
        opened = self._client.post("/local/session", json={"code": code})
        assert opened.status_code == 200, opened.text
        self._client.headers["x-arbora-page-session"] = opened.json()["session"]

    def post(self, op_id: str, params: dict[str, Any], **headers: str) -> Any:
        return self._client.post(f"/api/v1/ops/{op_id}", json=params, headers=headers)


def _one_agent(person: Any, runs: int = 1) -> dict[str, Any]:
    """A run that waits for the model, as number ``runs`` of those that wait."""
    if runs == 1:
        _Alone.asked.clear()
        _Alone.may_go_on.clear()
    part = Part(cast(Any, None), "", ())
    task = dict(person.start(part, "Please look something up.", None))
    real_boot._wait(
        lambda: _Alone.asked["first"] == runs, timeout=60, what="the model request"
    )
    return task


def _ended_without_another_step(person: Any, *tasks: dict[str, Any]) -> None:
    _are_cancelled(person, *tasks)
    _Alone.may_go_on.set()
    time.sleep(8)
    assert _Alone.asked["again"] == 0 and not _running(person)


@pytest.mark.spec("ARBORA-CAPACITY-R756.5")
@pytest.mark.spec("ARBORA-OPS-R022.2.36")
def test_the_same_holds_for_one_person_without_sign_in(tmp_path: Path) -> None:
    port = real_boot._free_port()
    pages = [real_boot._free_port() for _process in range(2)]
    models = json.dumps(cases._steered(port)).replace(
        "ARBORA_BOOT_MODEL_KEY", "SIMULATOR_PLACEHOLDER"
    )
    with (
        _gated(port, model=_Alone),
        anonymous_boot(tmp_path, CHAT_MODELS=models, **_page_at(pages[0])) as stack,
    ):
        # The question whether the agent is set up starts a run of its own.
        _Alone.may_go_on.set()
        _agent_is_set_up(stack)
        here = _local_person(stack["url"], stack["secret"])
        real_boot._wait(
            lambda: _Alone.asked["again"] == 1 and not _running(here),
            timeout=60,
            what="the end of the first run",
        )
        second, secret = stack["second_arbora"](**_page_at(pages[1]))
        there = _local_person(second, secret)
        page = cast(Any, _Page(pages[1], stack["root"]))

        task = _one_agent(here)
        there.cancel(task["id"])
        _ended_without_another_step(here, task)

        task = _one_agent(here)
        run = {"run_id": here.state(task["id"], [])["run_id"]}
        there._keyed(there.asks, "agents.tasks.pause", run)
        _Alone.may_go_on.set()
        time.sleep(8)
        assert _Alone.asked["again"] == 0
        assert _running(here)[run["run_id"]]["state"] == "paused"
        there._keyed(there.asks, "agents.tasks.resume", run)
        real_boot._wait(
            lambda: _state(here, task) in cases._ENDED, timeout=60, what="the end"
        )
        assert _state(here, task) == "done"
        assert dict(_Alone.asked) == {"first": 1, "again": 1}

        both = [_one_agent(here), _one_agent(there, runs=2)]
        # Every program of the person can read the secret; only the page is the person.
        told = there.asks.post(
            "agents.autonomy.stop", {}, **{"Idempotency-Key": uuid.uuid4().hex}
        )
        assert told.status_code == 403, told.text
        there._keyed(page, "agents.autonomy.stop", {})
        _ended_without_another_step(here, *both)
        for person in (here, there):
            assert _start_refused(person) == (403, "agents_stopped")
        there._keyed(page, "agents.autonomy.lift", {})
        # A process may know the old answer for one more second.
        time.sleep(1.5)
        here.cancel(_one_agent(here)["id"])


@pytest.mark.spec("ARBORA-A2A-R043")
@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
def test_five_agents_over_three_levels_pause_restart_and_stop(tmp_path: Path) -> None:
    with (
        bundled([_CASE]),
        template._served(tmp_path, _gated) as (person, fleet, stack),
    ):
        _paused_over_a_restart(person, fleet, stack)
        _stopped_in_the_middle(person, fleet)
