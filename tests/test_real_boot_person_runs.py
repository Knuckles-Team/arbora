"""People run agents under their own accounts on the real engine (ARBORA-OPS-R021.4.5.1.2.1).

Each case goes through the A2A door with the person's own token. The engine records who
submitted the run, and arbora's process works on it.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from tests._boot_model import REPLY
from tests.test_agents_start_real_engine import (
    _given,
    _message,
    _operation,
    _rpc,
)
from tests.test_real_boot import _booted_stack

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1"),
]

#: What a person's token carries for agent work, and no more.
EVERYDAY = ("kg:read", "kg:write", "mcp:discover", "mcp:delegate")


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _booted_stack(signer_grants=("tenant:boot",)) as booted:
        yield booted
        print(booted["logs"]())


def _token(stack: dict[str, Any], who: str) -> str:
    """A fresh sign-in of a person who holds everyday rights only."""
    return str(stack["mint"](who, roles=EVERYDAY, session_ref=uuid.uuid4().hex))


def _ask(stack: dict[str, Any], who: str, text: str) -> Any:
    message = {"message": _message(text, {})}
    return _rpc(stack, "message/stream", message, _token(stack, who))


def _task_ids(answer: Any) -> set[str]:
    frames = [
        json.loads(line.removeprefix("data: "))
        for line in answer.text.splitlines()
        if line.startswith("data: ")
    ]
    results = [frame.get("result") or {} for frame in frames]
    return {str(r["taskId"]) for r in results if r.get("taskId")}


def test_two_people_get_answers_and_each_sees_only_their_own_run(
    stack: dict[str, Any],
) -> None:
    tasks: dict[str, str] = {}
    for who in ("ada", "bea"):
        text = f"{who} {uuid.uuid4().hex}"
        began = time.monotonic()
        answer = _ask(stack, who, text)
        print(who, f"{time.monotonic() - began:.1f}s", answer.text[-1500:])
        assert answer.status_code == 200, answer.text
        assert REPLY in answer.text and '"completed"' in answer.text
        assert _given(stack, text), "the model was not called"
        [tasks[who]] = _task_ids(answer)
    for who in tasks:
        for owner, task in tasks.items():
            read = _rpc(stack, "tasks/get", {"id": task}, _token(stack, who)).json()
            assert ("result" in read) is (who == owner), read


def test_a_person_has_answers_after_a_restart(stack: dict[str, Any]) -> None:
    stack["restart_arbora"]()
    answer = _ask(stack, "ada", f"again {uuid.uuid4().hex}")
    assert REPLY in answer.text, answer.text[-1500:]


def test_a_disabled_person_gets_no_run_and_is_told_why(stack: dict[str, Any]) -> None:
    first = f"before {uuid.uuid4().hex}"
    assert REPLY in _ask(stack, "cleo", first).text
    listed = _operation(stack, "identity.users.list", {}).json()
    [user] = [u for u in _users(listed) if "cleo" in json.dumps(u)]
    done = _operation(
        stack, "identity.users.disable", {"principal_id": user["principal_id"]}
    )
    assert done.status_code == 200, done.text
    text = f"after {uuid.uuid4().hex}"
    began = time.monotonic()
    answer = _ask(stack, "cleo", text)
    print("disabled", answer.status_code, answer.text[-1500:])
    assert time.monotonic() - began < 30, "a refusal does not hang"
    assert '"completed"' not in answer.text and REPLY not in answer.text
    assert _given(stack, text) == []


def _users(body: Any) -> list[dict[str, Any]]:
    """The user rows of a list answer, wherever its envelope holds them."""
    if isinstance(body, list):
        return [row for item in body for row in _users(item)]
    if not isinstance(body, dict):
        return []
    if "principal_id" in body:
        return [body]
    return [row for value in body.values() for row in _users(value)]
