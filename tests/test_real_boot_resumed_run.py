"""No switch approves the calls of a run that arbora took up again (ARBORA-CAPACITY-R756.2).

The same agent makes the same destructive call twice. The first run works through, and the
switch of its person approves the call. The second one is paused, arbora dies, and its person
resumes it: then the call waits for a person, with the same switch on.
"""

from __future__ import annotations

import collections
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from tests import program_calls
from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import AGENT
from tests.scenarios import test_agent_graph_real_boot as tree
from tests.scenarios import test_use_cases as cases
from tests.test_real_boot_bypass import Host, served_with_switch
from tests.test_real_boot_governance import PERSON_ROLES

pytestmark = [
    pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-CAPACITY-R756.2"),
]


def _texts(request: dict[str, Any], role: str) -> list[str]:
    return [str(m["content"]) for m in request["messages"] if m["role"] == role]


class _Model(tree._Model):
    """Destroys the path that the person names, and sends the plan of the call back."""

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        given = _texts(request, "tool")
        plans = re.findall(r"plan_ref\W+([\w:-]+)", given[-1]) if given else []
        if len(given) > 1 or (given and not plans):
            return {"role": "assistant", "content": f"done: {given[-1]}"}
        told = " ".join(_texts(request, "user"))
        path = re.findall(r"/path-\w+", told)[-1]
        if not given:
            self.asked[path] += 1
            self.may_go_on.wait(60)
        return self._wipe(path, len(given), plans)

    @staticmethod
    def _wipe(path: str, number: int, plans: list[str]) -> dict[str, Any]:
        """The call that deletes, with the plan that arbora answered before."""
        call = {"server": real_boot.CONNECTOR, "tool": "wipe"}
        params = {**call, "arguments": {"path": path}}
        order = {"op": "fleet.call", "params": params, "execute": True}
        if plans:
            order["plan_ref"] = plans[0]
        function = program_calls.function("act", order)
        made = {"id": f"call-{number}", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [made]}


class _Person:
    """The person of the switch, who starts agents and looks at their runs."""

    def __init__(self, host: Host) -> None:
        roles = tuple(sorted({*PERSON_ROLES, *cases._RIGHTS}))
        issuer = host.held["issuer"]
        self._door = cases._Rpc(host.held, lambda: issuer.token(AGENT, roles=roles))

    def call(self, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        """A call; a preview that arbora shows first is accepted as it is."""
        headers = {"Idempotency-Key": uuid.uuid4().hex}
        answer = self._posted_once_set_up(op_id, params, headers)
        if answer.status_code == 428:
            headers["Arbora-Plan-Ref"] = answer.json()["error"]["details"]["plan_ref"]
            answer = self._door.post(op_id, {**params, "require_plan": True}, **headers)
        assert answer.status_code == 200, f"{op_id}: {answer.text[:1500]}"
        return dict(answer.json()["result"]["value"])

    def _posted_once_set_up(
        self, op_id: str, params: dict[str, Any], headers: dict[str, str]
    ) -> Any:
        """The answer, once arbora no longer says that it still sets the agent up."""
        until = time.monotonic() + 60
        while True:
            answer = self._door.post(op_id, params, **headers)
            setting_up = "agent_being_set_up" in answer.text
            if not setting_up or time.monotonic() > until:
                return answer
            time.sleep(1)

    def begun(self, path: str) -> dict[str, Any]:
        """A run that is at the model."""
        part = {"kind": "text", "text": f"Please wipe {path}"}
        message = {"kind": "message", "role": "user", "parts": [part], "metadata": {}}
        message |= {"messageId": uuid.uuid4().hex}
        task = self.call("agents.run", {"message": message, "blocking": False})
        real_boot._wait(
            lambda: _Model.asked[path] == 1, timeout=60, what="the model", logs=None
        )
        return {"task_id": task["id"], "run_id": self.state(task["id"])["run_id"]}

    def state(self, task: str) -> dict[str, Any]:
        read = self._door.post("agents.tasks.get", {"task_id": task})
        return dict(cases._told_state(read, []) or {})

    def outcomes(self, run: dict[str, Any], seconds: float) -> list[str]:
        """What became of the calls of the run, once it has ended or waits for a person."""
        still = {*cases._ENDED, "pending_approval"}
        real_boot._wait(
            lambda: self.state(run["task_id"]).get("state") in still,
            timeout=seconds,
            what="the end of the run or its question",
            logs=lambda: json.dumps(self.state(run["task_id"])),
        )
        read = self._door.answer("runs.calls", {**run, "limit": 100})
        print(json.dumps(read["calls"]))
        return [call["outcome"] for call in read["calls"]]


def test_the_switch_covers_a_run_and_not_the_one_that_was_taken_up_again(
    tmp_path: Path,
) -> None:
    port = real_boot._free_port()
    config = cases._installed(json.dumps(cases._steered(port)))
    with (
        tree._gated(port, model=_Model),
        served_with_switch(tmp_path / "switch", config) as host,
    ):
        host.switch.on()
        person = _Person(host)
        through = person.begun("/path-through")
        _Model.may_go_on.set()
        assert person.outcomes(through, 60)[-1] == "ok"
        assert "/path-through" in host.done()

        _Model.may_go_on.clear()
        paused = person.begun("/path-paused")
        person.call("agents.tasks.pause", {"run_id": paused["run_id"]})
        _Model.may_go_on.set()
        host.restart(real_boot._kill)
        person.call("agents.tasks.resume", {"run_id": paused["run_id"]})
        # It goes on when the hold of the dead process has passed: two minutes.
        assert {*person.outcomes(paused, 240)} == {"asked"}
        assert _Model.asked["/path-paused"] == 2
        assert "/path-paused" not in host.done()
