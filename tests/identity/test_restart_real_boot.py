"""What a restart does to the runs of people, on a real engine (ARBORA-A2A-R001.2.2.4)."""

from __future__ import annotations

import json
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from arbora.work_items import RUN_HOLD_SECONDS
from tests._boot_model import REPLY, SLOW_AFTER_TOOL_TRIGGER, TOOL_CALL_TRIGGER
from tests.identity.test_provider_sign_in_real_boot import (
    _ask,
    call,
    enter,
    run_command,
)
from tests.identity.test_sessions_end_real_boot import (
    TASK_PLAN,
    _all_ended,
    _ended,
    _is_up,
    _set_up,
    _slow,
    _working,
)
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _wait

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-A2A-R001.2.2.4"),
]


def _kill(process: Any) -> None:
    process.kill()
    process.wait(30)


_WISH = {"value": {"theme": "dark"}}


def _asks_and_waits() -> str:
    """A message whose run asks for a change and then works on."""
    wish = {"op": "preferences.set", "params": _WISH, "idempotency_key": "wish-1"}
    order = json.dumps({"tool": "act", "with": {**wish, "require_plan": True}})
    return f"{SLOW_AFTER_TOOL_TRIGGER} {TOOL_CALL_TRIGGER} {order}"


def _asked_for(stack: dict[str, Any]) -> str:
    """The plan that arbora answered to the run which asked for a change."""
    found: list[str] = []

    def told() -> bool:
        path = stack["model_requests"]
        rows = path.read_text().splitlines() if path.exists() else []
        told = json.dumps([json.loads(row)["told"] for row in rows])
        found[:] = re.findall(r"arbora_plan:[0-9a-f]+", told)
        return bool(found)

    _wait(told, timeout=90, what="the question of the run", logs=stack["logs"])
    return found[0]


def _confirmed(person: Any, plan_ref: str) -> Any:
    """The person confirms what the run asked for."""
    headers = {"Arbora-Plan-Ref": plan_ref, "Idempotency-Key": secrets.token_hex(8)}
    path = "/api/v1/ops/preferences.set"
    return person.send("POST", path, json=_WISH, headers=headers)


def _killed_in_the_middle(
    stack: dict[str, Any], env: Any, people: dict[str, Any]
) -> tuple[dict[str, str], str]:
    """Arbora dies during the three runs, and cleo's sessions end while it is away.

    The answer names the runs, and the plan that bob's run asked for.
    """

    def killed(process: Any) -> None:
        _kill(process)
        _all_ended(env, "cleo")

    with ThreadPoolExecutor(3) as other:
        # The model answers one request at a time, so bob's run asks before the others start.
        other.submit(_ask, people["bob"], _asks_and_waits())
        plan_ref = _asked_for(stack)
        for name in ("ada", "cleo"):
            other.submit(_ask, people[name], _slow())
        tasks = {name: _working(stack, p) for name, p in people.items()}
        stack["restart_arbora"](killed)
    _wait(
        lambda: _is_up(people["bob"]),
        timeout=120,
        what="the restart",
        logs=stack["logs"],
    )
    return tasks, plan_ref


# spec: ARBORA-A2A-R001.2.2.4
# spec: ARBORA-OPS-R918.35
@pytest.mark.spec("ARBORA-OPS-R918.35")
@pytest.mark.parametrize("settings", [{}, TASK_PLAN], ids=["plain", "stored-plan"])
def test_a_run_ends_when_arbora_dies_and_its_person_reads_why(
    settings: dict[str, str],
) -> None:
    """Two other people's sessions all end, while arbora is away and after it is back.

    Their runs name that reason instead. What bob's run asked for ends with the run.
    """
    with _set_up(**settings) as (stack, env, provider, browser):
        names = ("ada", "bob", "cleo")
        people = {name: enter(provider, browser, name) for name in names}
        tasks, plan_ref = _killed_in_the_middle(stack, env, people)
        _all_ended(env, "ada")
        limit = RUN_HOLD_SECONDS + 60
        assert _ended(stack, people["bob"], tasks["bob"], within=limit) == (
            "failed RUN_INTERRUPTED"
        )
        late = _confirmed(people["bob"], plan_ref)
        assert (late.status_code, "did not finish" in late.text) == (409, True), (
            f"{late.status_code} {late.text}\n{stack['logs']()[-8000:]}"
        )
        assert "dark" not in json.dumps(call(people["bob"], "preferences.get", {}))
        said = {
            name: _ended(
                stack, enter(provider, browser, name), tasks[name], within=limit
            )
            for name in ("ada", "cleo")
        }
        assert said == dict.fromkeys(("ada", "cleo"), "failed SESSIONS_ENDED")
        # Nothing of the old run stands in the way of a new one.
        status, text = _ask(people["bob"], "hello again")
        assert (status, REPLY in text) == (200, True), text[-3000:]


_WISH = {"value": {"theme": "dark"}}


# spec: ARBORA-A2A-R001.2.2.4
def test_what_a_run_asked_for_waits_for_its_person_across_a_restart() -> None:
    """The plan lies in the engine: the person confirms it afterwards, and it runs once."""
    wish = {
        "op": "preferences.set",
        "params": _WISH,
        "idempotency_key": "wish-1",
        "require_plan": True,
    }
    order = f"{TOOL_CALL_TRIGGER} {json.dumps({'tool': 'act', 'with': wish})}"
    with _set_up() as (stack, _env, provider, browser):
        ada = enter(provider, browser, "ada")
        _, text = _ask(ada, order)
        found = re.search(r"arbora_plan:[0-9a-f]+", text)
        assert found, text[-6000:]
        stack["restart_arbora"](_kill)
        _wait(lambda: _is_up(ada), timeout=120, what="the restart", logs=stack["logs"])
        assert "dark" not in json.dumps(call(ada, "preferences.get", {}))
        headers = {
            "Arbora-Plan-Ref": found[0],
            "Idempotency-Key": secrets.token_hex(8),
        }
        path = "/api/v1/ops/preferences.set"
        done = ada.send("POST", path, json=_WISH, headers=headers)
        assert done.status_code == 200, f"{done.text}\n{stack['logs']()[-8000:]}"
        assert "dark" in json.dumps(call(ada, "preferences.get", {}))


@pytest.mark.spec("ARBORA-A2A-R001.2.2.1")
def test_a_run_asks_after_the_sign_out_and_only_a_new_sign_in_answers() -> None:
    with _set_up() as (stack, _env, provider, browser):
        ada, copy = enter(provider, browser, "ada"), browser()
        copy.cookies = dict(ada.cookies)
        wish = {"op": "preferences.set", "params": _WISH, "idempotency_key": "wish-1"}
        order = json.dumps({"tool": "act", "with": {**wish, "require_plan": True}})
        with ThreadPoolExecutor(1) as other:
            other.submit(_ask, ada, f"{_slow()} {TOOL_CALL_TRIGGER} {order}")
            task = _working(stack, copy)
            assert ada.sign_out().status_code in (200, 204, 302)
            plan_ref = _asked_for(stack)
        assert _confirmed(copy, plan_ref).status_code in (401, 403)
        again = enter(provider, browser, "ada")
        assert "dark" not in json.dumps(call(again, "preferences.get", {}))
        ended = _ended(stack, again, task)
        done = _confirmed(again, plan_ref)
        assert done.status_code == 200, f"{ended} {done.text}"
        assert "dark" in json.dumps(call(again, "preferences.get", {}))


@pytest.mark.spec("ARBORA-A2A-R001.2.2.1")
def test_a_right_that_the_person_loses_in_the_middle_ends_the_run() -> None:
    with _set_up(ARBORA_EDITOR_CLAIM="groups=writers") as (
        stack,
        env,
        provider,
        browser,
    ):
        code, out = run_command(env, "setup")
        assert code == 0, out
        ada = enter(provider, browser, "ada", groups=["writers"])
        with ThreadPoolExecutor(1) as other:
            other.submit(_ask, ada, _slow())
            task = _working(stack, ada)
            # The provider takes her out of the group; her next sign-in says so.
            again = enter(provider, browser, "ada", groups=["staff"])
            assert _ended(stack, again, task) == "failed RIGHT_LOST"
