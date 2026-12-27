"""What ends with a sign-out, a lost role and the end of all sessions, and what goes on.

People sign in at the fixture's provider with the basic role (ARBORA-IDENTITY-R055).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from arbora.api.invoke.asked_questions import plan_ref_of
from tests._boot_model import REPLY, SLOW_REPLY_TRIGGER, TOOL_CALL_TRIGGER
from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_provider_sign_in_real_boot import (
    CLIENT,
    _api,
    _ask,
    _is_out,
    call,
    enter,
    installation,
)
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _wait

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-IDENTITY-R055"),
]


#: The setting with which the engine stores the plan of each run.
TASK_PLAN = {
    "ARBORA_TASK_PLAN": json.dumps(
        {"policy": {"policy": "default"}, "max_concurrency": 1, "max_steps": 4}
    )
}


@contextlib.contextmanager
def _set_up(**settings: Any) -> Iterator[tuple[Any, Any, Any, Any]]:
    with installation(**settings) as (stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        yield stack, env, provider, browser


def _tasks(person: Any) -> dict[str, dict[str, Any]]:
    status, answer = call(person, "agents.tasks.list", {})
    assert status == 200, answer
    return {row["task_id"]: row for row in answer["result"]["value"]["items"]}


def _events_of_the_one_run(person: Any) -> list[str]:
    [(task, row)] = _tasks(person).items()
    params = {"run_id": row["run_id"], "task_id": task}
    status, answer = call(person, "runs.events", params)
    assert status == 200, answer
    return [event["type"] for event in answer["result"]["value"]["events"]]


def _states(person: Any) -> list[str]:
    return sorted(row["state"] for row in _tasks(person).values())


def _working(stack: dict[str, Any], person: Any) -> str:
    """The id of the person's one run that works now."""
    found: list[str] = []

    def listed() -> bool:
        rows = _tasks(person)
        found[:] = [k for k, row in rows.items() if row["state"] == "active"]
        return bool(found)

    _wait(listed, timeout=60, what="a working run", logs=stack["logs"])
    return found[0]


def _ended(
    stack: dict[str, Any], person: Any, task: str, *, within: float = 150
) -> str:
    """How the run ended, as its person reads it: the state and the reason of a failure."""
    seen: list[Any] = []

    def ended() -> bool:
        status, answer = call(person, "agents.tasks.get", {"task_id": task})
        assert status == 200, answer
        seen[:] = [answer["result"]["value"]]
        return seen[0]["state"] not in ("queued", "active", "pending_approval")

    _wait(ended, timeout=within, what="the end of the run", logs=stack["logs"])
    return f"{seen[0]['state']} {seen[0]['error_code']}"


def _sent_with_its_plan(person: Any, operation: str, body: dict[str, Any]) -> Any:
    """The answer to a change that comes back with the plan which the person saw."""
    answer = call(person, operation, body)[1]
    if not (reference := answer["error"]["details"].get("plan_ref")):
        body = {**body, "require_plan": True}
        reference = call(person, operation, body)[1]["error"]["details"]["plan_ref"]
    headers = {
        "Idempotency-Key": secrets.token_hex(8),
        "Arbora-Plan-Ref": reference,
    }
    path = f"/api/v1/ops/{operation}"
    return person.send("POST", path, json=body, headers=headers)


def _question(said: str) -> str:
    """The plan behind the page that a waiting run names to its person."""
    found = re.search(r"/console/approve/(action_approval:[0-9a-f]+)", said)
    assert found, said[-3000:]
    return plan_ref_of(found[1])


def _slow() -> str:
    return f"{SLOW_REPLY_TRIGGER} {uuid.uuid4().hex}"


def _all_ended(env: Any, person: str) -> None:
    code, out = run_command(env, "end-sessions", "--person", person)
    assert code == 0, out


def test_a_sign_out_ends_the_cookie_for_good_and_no_run() -> None:
    with _set_up() as (stack, _env, provider, browser):
        ada = enter(provider, browser, "ada")
        copy = browser()
        copy.cookies = dict(ada.cookies)
        assert call(copy, "agents.tasks.list", {})[0] == 200
        with ThreadPoolExecutor(1) as other:
            other.submit(_ask, ada, _slow())
            task = _working(stack, copy)
            assert ada.sign_out().status_code in (200, 204, 302)

            def refused() -> bool:
                with contextlib.suppress(httpx.HTTPError, ValueError):
                    signed_in = copy.session().get("authenticated")
                    return (
                        signed_in is False
                        and call(copy, "agents.tasks.list", {})[0] == 401
                    )
                return False

            assert refused()
            again = enter(provider, browser, "ada")
            assert _ended(stack, again, task) == "done None"
        stack["restart_arbora"]()
        _wait(
            lambda: _is_up(again), timeout=120, what="the restart", logs=stack["logs"]
        )
        assert refused()


def _is_up(person: Any) -> bool:
    with contextlib.suppress(httpx.HTTPError, ValueError):
        return person.session().get("authenticated") is True
    return False


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
def test_the_basic_role_stops_a_run_and_reads_its_events() -> None:
    with _set_up() as (stack, _env, provider, browser):
        ada, bob = enter(provider, browser, "ada"), enter(provider, browser, "bob")
        assert REPLY in _ask(ada, "Hello.")[1]
        [(done, row)] = _tasks(ada).items()
        named = {"run_id": row["run_id"], "task_id": done}
        status, answer = call(ada, "runs.events", named)
        assert status == 200, answer
        page = answer["result"]["value"]
        assert (page["availability"], page["terminal"]) == ("available", True), page
        assert page["events"][-1]["type"] == "graph_complete", page
        foreign = call(bob, "runs.events", named)[1]
        assert "graph_complete" not in json.dumps(foreign), foreign
        with ThreadPoolExecutor(1) as other:
            asked = other.submit(_ask, ada, _slow())
            task = _working(stack, ada)
            began = time.monotonic()
            status, answer = call(ada, "agents.tasks.cancel", {"task_id": task})
            assert status == 200, answer
            assert _ended(stack, ada, task).startswith("failed CANCEL")
            assert time.monotonic() - began < 30
            said = asked.result(timeout=60)[1]
            assert (REPLY in said, "This run was stopped" in said) == (False, True), (
                said
            )
        # The chat did not start the stopped message once more.
        assert _states(ada) == ["done", "failed"]


def test_the_end_of_all_sessions_ends_a_working_run_and_a_new_sign_in_works() -> None:
    with _set_up() as (stack, env, provider, browser):
        ada = enter(provider, browser, "ada")
        issued = int(time.time())
        tool = provider._token("ada", {"iat": issued - 60, "azp": "tool"})
        with ThreadPoolExecutor(1) as other:
            other.submit(_ask, ada, _slow())
            task = _working(stack, ada)
            _all_ended(env, "ada")
            locked = time.time()
            _is_out(stack, tool, 401, "TOKEN_SUPERSEDED")
            time.sleep(max(0.0, locked + 32 - time.time()))
            again = enter(provider, browser, "ada")
            said = _ended(stack, again, task)
        assert said == "failed SESSIONS_ENDED"
        assert REPLY in _ask(again, "Hello again.")[1]


def _synced(env: dict[str, str], *order: str) -> dict[str, Any]:
    """What one run of the directory sync did, and the roles the person has after it."""
    done = subprocess.run(
        [sys.executable, "-m", "tests.identity._sync_once", *order],
        env={**env, "PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-4000:]
    said = re.findall(r"the directory sync left .*", done.stderr)
    return {**json.loads(done.stdout.splitlines()[-1]), "said": said}


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_a_role_that_the_directory_takes_is_not_brought_back_by_an_old_token() -> None:

    def administers(token: str) -> bool:
        """The rights are checked first; an administrator is then sent to the page."""
        answer = _api(stack, token, "identity.users.list")
        assert answer.status_code == 403, answer.text
        return "CONSOLE_ORIGIN_REQUIRED" in answer.text

    with _set_up() as (stack, env, provider, browser):
        assert enter(provider, browser, "ada")
        # Somebody else administers, so the last administrator is not at stake.
        root = provider._token("root", {"groups": ["it"]})
        assert administers(root)
        chosen = _synced(env, "ada", "in", "unstated")
        assert "administrator" not in chosen["roles"], json.dumps(chosen)
        assert (chosen["updated"], chosen["refused"]) == (0, 1), json.dumps(chosen)
        given = _synced(env, "ada", "in")
        assert "administrator" in given["roles"], json.dumps(given)
        assert {"user", "person"} <= set(given["roles"]), json.dumps(given)
        assert given["refused"] == 0, json.dumps(given)
        issued = int(time.time())
        old = provider._token("ada", {"iat": issued - 60, "azp": CLIENT})
        assert administers(old)
        taken = _synced(env, "ada", "out")
        assert "administrator" not in taken["roles"], taken
        assert (taken["withdrawn"], taken["refused"]) == (1, 0), taken
        _is_out(stack, old, 401, "TOKEN_SUPERSEDED")
        # Issued a moment after the loss: it opens the door, but gives no lost right.
        young = provider._token("ada", {"azp": CLIENT})
        assert not administers(young)


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
def test_the_run_of_a_person_with_a_stored_plan_ends_with_an_answer() -> None:
    with _set_up(**TASK_PLAN) as (stack, _env, provider, browser):
        ada = enter(provider, browser, "ada")
        status, text = _ask(ada, "Hello.")
        shown = f"{status} {text[-3000:]}\n{json.dumps(_tasks(ada))[-3000:]}"
        assert REPLY in text, f"{shown}\n{stack['logs']()[-15000:]}"
        kinds = _events_of_the_one_run(ada)
        # Only a run that follows a stored plan starts tasks of its own.
        assert {"task_started", "graph_complete"} <= set(kinds), kinds


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
def test_a_changing_tool_inside_a_run_still_asks_the_person() -> None:
    """The run started without a confirmation; what it wants to change needs one."""
    wish = {
        "op": "preferences.set",
        "params": {"value": {"theme": "dark"}},
        "idempotency_key": "wish-1",
    }
    order = f"{TOOL_CALL_TRIGGER} {json.dumps({'tool': 'act', 'with': wish})}"
    with _set_up() as (stack, _env, provider, browser):
        ada = enter(provider, browser, "ada")
        status, text = _ask(ada, order)
        assert (status, "CONFIRMATION_REQUIRED" in text) == (200, True), (
            f"{text[-6000:]}\n{stack['logs']()[-8000:]}"
        )
        kept = call(ada, "preferences.get", {})
        assert "dark" not in json.dumps(kept), kept


@pytest.mark.spec("ARBORA-OPS-R867.14")
def test_a_run_can_not_confirm_its_own_plan_and_its_person_can() -> None:
    """Under a provider too: only the person of the run says yes to it."""
    wish: dict[str, Any] = {
        "op": "preferences.set",
        "params": {"value": {"theme": "dark"}},
    }
    wish |= {"idempotency_key": "wish-1", "require_plan": True}

    def order(**more: str) -> str:
        call_ = {"tool": "act", "with": {**wish, **more}}
        return f"{TOOL_CALL_TRIGGER} {json.dumps(call_)}"

    with _set_up() as (stack, _env, provider, browser):
        ada = enter(provider, browser, "ada")
        _status, asked = _ask(ada, order())
        plan_ref = _question(asked)
        _status, sent_back = _ask(ada, order(plan_ref=plan_ref))
        assert "approval_pending" in sent_back, sent_back[-6000:]
        assert "dark" not in json.dumps(call(ada, "preferences.get", {}))
        headers = {"Arbora-Plan-Ref": plan_ref, "Idempotency-Key": "ada-says-yes"}
        path = "/api/v1/ops/preferences.set"
        done = ada.send("POST", path, json=wish["params"], headers=headers)
        assert done.status_code == 200, f"{done.text}\n{stack['logs']()[-8000:]}"
        assert "dark" in json.dumps(call(ada, "preferences.get", {}))
