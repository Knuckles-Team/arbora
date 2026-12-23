"""What a restart does to the runs of people, on a real engine (ARBORA-A2A-R001.2.2.4)."""

from __future__ import annotations

import json
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from arbora.work_items import RUN_HOLD_SECONDS
from tests._boot_model import REPLY, TOOL_CALL_TRIGGER
from tests.identity.test_provider_sign_in_real_boot import _ask, call, enter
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


# spec: ARBORA-A2A-R001.2.2.4
@pytest.mark.parametrize("settings", [{}, TASK_PLAN], ids=["plain", "stored-plan"])
def test_a_run_ends_when_arbora_dies_and_its_person_reads_why(
    settings: dict[str, str],
) -> None:
    """The run of a person whose sessions were all ended names that reason instead."""
    with _set_up(**settings) as (stack, env, provider, browser):
        people = {name: enter(provider, browser, name) for name in ("ada", "bob")}
        with ThreadPoolExecutor(2) as other:
            for person in people.values():
                other.submit(_ask, person, _slow())
            tasks = {name: _working(stack, p) for name, p in people.items()}
            stack["restart_arbora"](_kill)
        _wait(
            lambda: _is_up(people["bob"]),
            timeout=120,
            what="the restart",
            logs=stack["logs"],
        )
        _all_ended(env, "ada")
        limit = RUN_HOLD_SECONDS + 60
        assert _ended(stack, people["bob"], tasks["bob"], within=limit) == (
            "failed RUN_INTERRUPTED"
        )
        people["ada"] = enter(provider, browser, "ada")
        assert _ended(stack, people["ada"], tasks["ada"], within=limit) == (
            "failed SESSIONS_ENDED"
        )
        # Nothing of the old run stands in the way of a new one.
        status, text = _ask(people["bob"], "hello again")
        assert (status, REPLY in text) == (200, True), text[-3000:]


_WISH = {"value": {"theme": "dark"}}


# spec: ARBORA-A2A-R001.2.2.4
def test_what_a_run_asked_for_waits_for_its_person_across_a_restart() -> None:
    """The plan lies in the engine: the person confirms it afterwards, and it runs once."""
    wish = {"op": "preferences.set", "params": _WISH, "idempotency_key": "wish-1"}
    wish["require_plan"] = True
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
