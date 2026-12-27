"""Every shipped agent starts on the real engine with its own instructions and tools.

The stack is a whole arbora with its engine, its identity provider and a model that
records what it is given. The people and the process are in the tenant ``boot``, which the
installation names; none of them is in a default tenant.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from arbora.builtin_agents.catalog import FOLDER_AGENTS
from arbora.builtin_agents.content import (
    DEFAULT_AGENT_IDS,
    ShippedAgent,
    shipped_agents,
)
from tests._boot_model import PROGRAM, REPLY
from tests.test_real_boot import OPERATOR_SUBJECT, _booted_stack, pytestmark

__all__ = ["pytestmark"]

#: The harness adds these to every run, whatever its agent (ARBORA-OPS-R872).
HARNESS_TOOLS = {"knowledge_flag", "skills_friction_report", "update_plan"}


#: An agent of a folder starts only in a session there (ARBORA-BUILTIN-R097).
OTHERS = sorted(set(shipped_agents()) - set(DEFAULT_AGENT_IDS) - FOLDER_AGENTS)


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _booted_stack(signer_grants=("tenant:boot",)) as booted:
        yield booted
        for line in booted["log_path"].read_text(errors="replace").splitlines():
            if "shipped" in line:
                print("LOG", line[:500])
        print(booted["logs"]())


def _operator(stack: dict[str, Any]) -> str:
    """A fresh sign-in of the operator."""
    return str(
        stack["mint"](
            OPERATOR_SUBJECT, roles=stack["token_roles"], session_ref=uuid.uuid4().hex
        )
    )


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": uuid.uuid4().hex,
    }


def _message(text: str, metadata: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "message",
        "role": "user",
        "parts": [{"kind": "text", "text": text}],
        "messageId": uuid.uuid4().hex,
        "metadata": metadata,
    }


def _set_up(ask: Callable[[], Any]) -> Any:
    """The answer once arbora has set up the agent; it says itself how long to wait."""
    deadline = time.monotonic() + 90
    while True:
        answer = ask()
        details = (answer.json().get("error") or {}).get("details") or {}
        if details.get("reason") != "agent_being_set_up":
            return answer
        assert time.monotonic() < deadline, answer.text
        time.sleep(details["retry_after_s"])


def _operation(stack: dict[str, Any], op_id: str, params: dict[str, Any]) -> Any:
    return _set_up(lambda: _asked(stack, op_id, params))


def _asked(stack: dict[str, Any], op_id: str, params: dict[str, Any]) -> Any:
    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    token = _operator(stack)
    answer = httpx.post(url, json=params, headers=_headers(token), timeout=120)
    if answer.status_code != 428:
        return answer
    body = {**params, "require_plan": True}
    bearer = {"Authorization": f"Bearer {token}"}
    preview = httpx.post(url, json=body, headers=bearer, timeout=120)
    plan = preview.json()["error"]["details"]["plan_ref"]
    keyed = {**_headers(token), "Arbora-Plan-Ref": plan}
    return httpx.post(url, json=body, headers=keyed, timeout=120)


def _rpc(stack: dict[str, Any], method: str, params: dict[str, Any], token: str) -> Any:
    body = {"jsonrpc": "2.0", "id": "1", "method": method, "params": params}
    return httpx.post(
        f"{stack['base_url']}/a2a",
        json=body,
        headers=_headers(token),
        timeout=120,
    )


def _task(body: Any) -> dict[str, Any]:
    while isinstance(body, dict) and "status" not in body:
        body = body.get("value") or body.get("result")
    assert isinstance(body, dict), body
    return body


def _finished(stack: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 90
    while task["status"]["state"] not in {"completed", "failed", "canceled"}:
        assert time.monotonic() < deadline, task
        time.sleep(0.5)
        answer = _operation(stack, "agents.tasks.get", {"task_id": task["id"]})
        task = _task(answer.json())
    return task


def _given(stack: dict[str, Any], text: str) -> list[dict[str, Any]]:
    """What the model was given in the run whose message holds ``text``."""
    path = stack["model_requests"]
    rows = path.read_text().splitlines() if path.exists() else []
    return [row for row in map(json.loads, rows) if text in json.dumps(row["user"])]


def _through_run(stack: dict[str, Any], text: str, metadata: dict[str, Any]) -> str:
    answer = _operation(stack, "agents.run", {"message": _message(text, metadata)})
    assert answer.status_code == 200, answer.text
    task = _finished(stack, _task(answer.json()))
    assert task["status"]["state"] == "completed", task
    return json.dumps(task)


def _through_stream(stack: dict[str, Any], text: str, metadata: dict[str, Any]) -> str:
    message = {"message": _message(text, metadata)}
    answer = _rpc(stack, "message/stream", message, _operator(stack))
    assert answer.status_code == 200, answer.text
    assert '"completed"' in answer.text, answer.text[-1500:]
    return answer.text


def _assert_given(stack: dict[str, Any], text: str, agent: ShippedAgent) -> None:
    """The model got exactly this agent's instructions and tools."""
    rows = _given(stack, text)
    assert rows, "the model was not called"
    for row in rows:
        system = "\n".join(map(str, row["system"]))
        assert agent.instructions().strip() in system
        assert set(row["tools"]) <= {PROGRAM, "update_plan"}
        assert set(row["functions"]) - HARNESS_TOOLS == set(agent.tool_names)
        others = (a for a in shipped_agents().values() if a.prompt != agent.prompt)
        assert not [o.agent_id for o in others if o.prompt.content.decode() in system]


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("door", [_through_run, _through_stream])
@pytest.mark.parametrize("name", ["", "webui-assistant"])
def test_the_default_agent_answers_with_its_instructions_and_tools(
    stack: dict[str, Any], door: Any, name: str
) -> None:
    text = f"default {uuid.uuid4().hex}"
    began = time.monotonic()
    answer = door(stack, text, {"agent_name": name} if name else {})
    print(door.__name__, f"{time.monotonic() - began:.1f}s", answer[-1200:])
    print("MODEL", json.dumps(_given(stack, text))[:6000])
    assert REPLY in answer
    _assert_given(stack, text, shipped_agents()[name or "arbora"])


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("name", OTHERS)
def test_every_shipped_agent_starts_with_its_own_instructions_and_tools(
    stack: dict[str, Any], name: str
) -> None:
    text = f"{name} {uuid.uuid4().hex}"
    _through_run(stack, text, {"agent_name": name})
    _assert_given(stack, text, shipped_agents()[name])


@pytest.mark.spec("ARBORA-OPS-R872")
def test_the_agents_start_after_a_restart(stack: dict[str, Any]) -> None:
    """The second start finds its library in the store and publishes nothing new."""
    stack["restart_arbora"]()
    text = f"again {uuid.uuid4().hex}"
    assert REPLY in _through_run(stack, text, {})
    _assert_given(stack, text, shipped_agents()["arbora"])
