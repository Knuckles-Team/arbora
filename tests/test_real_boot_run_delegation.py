"""A run works under its delegation from start to end, on a real engine (ARBORA-A2A-R001.2.2.1).

The tokens live for seconds, and the model takes a minute for each answer.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import httpx
import pytest

from arbora.work_items import RUN_HOLD_SECONDS
from tests._boot_model import SLOW_REPLY_TRIGGER, TOOL_CALL_TRIGGER
from tests.test_agents_start_real_engine import _message
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    TENANT_GRAPH,
    _booted_stack,
    _person_id,
    _process_client,
    _wait,
)
from tests.test_real_boot_person_runs import EVERYDAY, _until_asked
from tests.test_real_boot_second_try import _agents_published

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-A2A-R001.2.2.1"),
]
TOKEN_S = 20
#: The everyday rights, and the own preferences that the run asks to change.
_RIGHTS = (*EVERYDAY, "kv:read", "kv:write")
_WISH = {"value": {"theme": "dark"}}


def _token(stack: dict[str, Any], seconds: int = 300) -> str:
    ref = uuid.uuid4().hex
    return str(stack["mint"]("ada", ttl=seconds, roles=_RIGHTS, session_ref=ref))


def _send(
    stack: dict[str, Any], token: str, op_id: str, params: Any, **headers: str
) -> httpx.Response:
    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    bearer = {"Authorization": f"Bearer {token}", "Idempotency-Key": uuid.uuid4().hex}
    return httpx.post(url, json=params, headers={**bearer, **headers}, timeout=120)


def _started(stack: dict[str, Any], token: str) -> str:
    """The id of a run whose model orders a change after a minute."""
    wish = {"op": "preferences.set", "params": _WISH, "idempotency_key": "wish-1"}
    order = json.dumps({"tool": "act", "with": {**wish, "require_plan": True}})
    mark = uuid.uuid4().hex
    text = f"{SLOW_REPLY_TRIGGER} {mark} {TOOL_CALL_TRIGGER} {order}"
    asked = {"message": _message(text, {}), "blocking": False}
    answer = _send(stack, token, "agents.run", asked)
    if answer.status_code == 428:  # a fresh engine asks before every write
        plan = answer.json()["error"]["details"]["plan_ref"]
        keyed = {"Arbora-Plan-Ref": plan}
        answer = _send(stack, token, "agents.run", asked, **keyed)
    assert answer.status_code == 200, f"{answer.text}\n{stack['logs']()[-6000:]}"
    _until_asked(stack, mark)
    return str(answer.json()["result"]["value"]["id"])


def _task(stack: dict[str, Any], run: str) -> dict[str, Any]:
    token = _token(stack)
    read = _send(stack, token, "agents.tasks.get", {"task_id": run})
    assert read.status_code == 200, read.text
    return dict(read.json()["result"]["value"])


def _ended(stack: dict[str, Any], run: str, within: float) -> dict[str, Any]:
    """What its person reads about a run once it has ended."""
    until = time.monotonic() + within
    while (task := _task(stack, run))["state"] in (
        "active",
        "submitted",
        "working",
    ):
        assert time.monotonic() < until, f"{task}\n{stack['logs']()[-8000:]}"
        time.sleep(2)
    return task


def test_a_run_works_on_after_its_token_has_ended() -> None:
    with _booted_stack(signer_grants=("tenant:boot",)) as stack:
        _agents_published(stack)
        run = _started(stack, _token(stack, TOKEN_S))
        task = _ended(stack, run, 240)
        # The model answered twice, a minute each; the tool call in between was served.
        assert task["state"] == "open_questions", f"{task}\n{stack['logs']()[-8000:]}"
        assert [asked["op"] for asked in task["open_questions"]] == ["preferences.set"]
        assert "keepalive renewal failed" not in stack["logs"]()


@pytest.mark.parametrize("away", [False, True], ids=["serving", "restarted"])
def test_the_end_is_stored_also_when_the_delegation_has_ended(away: bool) -> None:
    short = {"ARBORA_RUN_MAX_LIFETIME_SECONDS": "30"}
    with _booted_stack(signer_grants=("tenant:boot",), extra_env=short) as stack:
        _agents_published(stack)
        run = _started(stack, _token(stack, TOKEN_S))
        if away:

            def killed(process: Any) -> None:
                process.kill()
                process.wait(30)
                time.sleep(30)

            stack["restart_arbora"](killed)
        task = _ended(stack, run, RUN_HOLD_SECONDS + 120)
        print("task", json.dumps(task)[-3000:])
        assert task["state"] == "failed"
        said = json.dumps(task)
        assert ("DELEGATION_INVALID" if away else "DELEGATION_ENDED") in said, said


async def _status(stack: dict[str, Any], person: str, status: str) -> None:
    """What the host's command does; the page would ask for a new sign-in."""
    from arbora.identity.engine_admin import EngineIdentityAdmin

    asked = {"principal_id": person, "status": status}
    async with _process_client(stack, ("identity:admin",)) as (client, claims):
        await EngineIdentityAdmin(graph=TENANT_GRAPH).identity(
            client, claims, "user", "set_status", asked, expect="done"
        )


def _refused(stack: dict[str, Any]) -> None:
    """Wait until the next call of a run was refused, while its person can not ask.

    The log hides the reason; the person reads it afterwards.
    """
    _wait(
        lambda: "RunWorkerRefused" in stack["logs"](),
        timeout=120,
        what="the refused call of the run",
        logs=stack["logs"],
    )


def test_a_person_disabled_in_the_middle_ends_the_run() -> None:
    with _booted_stack(signer_grants=("tenant:boot",)) as stack:
        _agents_published(stack)
        run = _started(stack, _token(stack))
        person = _person_id(stack, "ada")
        asyncio.run(_status(stack, person, "disabled"))
        _refused(stack)
        asyncio.run(_status(stack, person, "active"))
        time.sleep(32)  # a disabling refuses the sign-ins of its next seconds
        task = _ended(stack, run, 60)
        assert (task["state"], task["error_code"]) == ("failed", "PERSON_DISABLED")
