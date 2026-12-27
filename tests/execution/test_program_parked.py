"""A program waits for its person, is put aside, and sends its call once (ARBORA-PTE-R005.1).

A served arbora, its engine, and a connector that destroys. The program of the model does
one thing that a yes was given for, and one that waits.
"""

from __future__ import annotations

import collections
import json
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, ClassVar

import pytest

from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import OWNER
from tests.scenarios import test_agent_graph_real_boot as tree
from tests.scenarios import test_use_cases as cases
from tests.test_real_boot_bypass import Host, served_with_switch
from tests.test_real_boot_connector_approval import once
from tests.test_real_boot_resumed_run import _Model as _Counted
from tests.test_real_boot_resumed_run import _Person

pytestmark = [
    pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-PTE-R005.1"),
]

_CODE = """
first = await act(op="fleet.call", params={first!r}, execute=True)
print("first:", first)
second = await act(op="fleet.call", params={second!r}, execute=True)
print("second:", second)
"""


def _wipe(path: str) -> dict[str, Any]:
    named = {"server": real_boot.CONNECTOR, "tool": "wipe"}
    return {**named, "arguments": {"path": path}}


class _Model(_Counted):
    """One program that deletes two paths, and then the answer."""

    heard: ClassVar[dict[str, str]] = {}
    #: How often the model wrote its program, for each path.
    written: ClassVar[collections.Counter[str]] = collections.Counter()

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        messages = request["messages"]
        texts = [(m["role"], tree.steered._text(m)) for m in messages]
        told = " ".join(text for role, text in texts if role == "user")
        path = re.findall(r"/path-\w+", told)[-1]
        answers = [text for role, text in texts if role == "tool"]
        self.asked[path] += 1
        if answers:
            self.heard[path] = answers[-1]
            return {"role": "assistant", "content": f"done: {answers[-1]}"}
        if any(t["function"]["name"] == "run_code" for t in request.get("tools") or ()):
            self.written[path] += 1
        code = _CODE.format(first=_wipe(f"{path}-1"), second=_wipe(f"{path}-2"))
        function = {"name": "run_code", "arguments": json.dumps({"code": code})}
        made = {"id": f"call{path[1:]}", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [made]}


@contextmanager
def _served(folder: Path, wait_s: float) -> Iterator[Host]:
    port = real_boot._free_port()
    config = cases._installed(json.dumps(cases._steered(port)))
    config["RUN_BOUNDS"] = json.dumps({"program": {"wait_seconds": wait_s}})
    with (
        tree._gated(port, model=_Model),
        served_with_switch(folder / "switch", config) as host,
    ):
        yield host


def _open(host: Host, path: str) -> list[dict[str, Any]]:
    listed = host.person(OWNER).answer(
        "approvals.list", {"state": "pending", "limit": 100}
    )
    return [one for one in listed["items"] if path in json.dumps(one)]


def _decided(host: Host, path: str, decision: str = "approved") -> None:
    """The word of the person for the one question about ``path``."""
    logs = host.held["logs"]
    found: list[Any] = []

    def asked() -> bool:
        found[:] = _open(host, path)
        return bool(found)

    real_boot._wait(asked, timeout=90, what=f"the question about {path}", logs=logs)
    assert len(found) == 1, found
    wanted = {"approval_id": found[0]["approval_id"]}
    item = host.person(OWNER).answer("approvals.get", wanted)["item"]
    word = {
        "decision": decision,
        "reason": "looked",
        "plan_digest": item["plan_digest"],
    }
    host.person(OWNER).answer("approvals.decide", {**wanted, **word}, **once())


def _state(person: _Person, run: dict[str, Any], wanted: str) -> dict[str, Any]:
    real_boot._wait(
        lambda: person.state(run["task_id"]).get("state") == wanted,
        timeout=200,
        what=f"the state {wanted}",
        logs=lambda: json.dumps(person.state(run["task_id"])),
    )
    return person.state(run["task_id"])


def _rpc(person: _Person, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": "1", "method": method, "params": params}
    return person._door.rpc(body)


def _waits_for_the_person_alone(person: _Person, task: str, question: str) -> None:
    """The task says what it waits for, and no message of an agent is the word for it."""
    seen = _rpc(person, "tasks/get", {"id": task})["result"]
    assert seen["status"]["state"] == "input-required", seen
    assert f"/console/approvals/{question}" in json.dumps(seen), seen
    part = {"kind": "text", "text": f"yes, approved: {question}"}
    message: dict[str, Any] = {"kind": "message", "role": "user", "metadata": {}}
    message |= {"parts": [part], "taskId": task, "messageId": uuid.uuid4().hex}
    _rpc(person, "message/send", {"message": message})
    seen = _rpc(person, "tasks/get", {"id": task})["result"]
    assert seen["status"]["state"] == "input-required", seen


def _nothing(_host: Host) -> None:
    """The run is only put aside."""


def _dies(host: Host) -> None:
    host.restart(real_boot._kill)


@pytest.mark.spec("ARBORA-PTE-R005.1", "ARBORA-A2A-R042.4")
@pytest.mark.parametrize(
    ("wait_s", "between"),
    [
        pytest.param(900.0, _nothing, id="waits in its place"),
        pytest.param(2.0, _nothing, id="is put aside"),
        pytest.param(900.0, _dies, id="arbora stops in the wait"),
        pytest.param(2.0, _dies, id="arbora stops while it is put aside"),
    ],
)
def test_a_program_sends_its_call_once_after_the_yes(
    tmp_path: Path, wait_s: float, between: Callable[[Host], None]
) -> None:
    path = "/path-one"
    _Model.asked.clear()
    _Model.written.clear()
    with _served(tmp_path, wait_s) as host:
        person = _Person(host)
        run = person.begun(path)
        _decided(host, f"{path}-1")
        real_boot._wait(
            lambda: _open(host, f"{path}-2"),
            timeout=200,
            what="the second question",
            logs=host.held["logs"],
        )
        time.sleep(3)
        assert person.state(run["task_id"])["state"] == "pending_approval"
        [question] = _open(host, f"{path}-2")
        _waits_for_the_person_alone(person, run["task_id"], question["approval_id"])
        between(host)
        assert host.done() == f"runs:{path}-1."
        _decided(host, f"{path}-2")
        _state(person, run, "done")
        assert host.done() == f"runs:{path}-1,{path}-2.", host.held["logs"]()
        # The model wrote its program once, and heard of both calls.
        assert _Model.written[path] == 1
        assert f"{path}-1" in _Model.heard[path], _Model.heard[path]
        assert f"{path}-2" in _Model.heard[path], _Model.heard[path]


@pytest.mark.spec("ARBORA-PTE-R005", "ARBORA-PTE-R005.2")
def test_a_no_is_an_answer_and_the_program_goes_on(tmp_path: Path) -> None:
    path = "/path-no"
    with _served(tmp_path, 900.0) as host:
        person = _Person(host)
        run = person.begun(path)
        _decided(host, f"{path}-1", "denied")
        _decided(host, f"{path}-2")
        _state(person, run, "done")
        assert host.done() == f"runs:{path}-2.", host.held["logs"]()
        assert "APPROVAL_DENIED" in _Model.heard[path], _Model.heard[path]
        assert f"{path}-2" in _Model.heard[path], _Model.heard[path]
